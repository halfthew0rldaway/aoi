"""Safety and behavior tests for staged personal content and universal search."""
from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore
from friday_chat import _select_tools_for_message
import friday_chat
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


def test_unified_search_covers_calendar_research_sessions_and_artifacts(tmp_path: Path) -> None:
    personal_os = PersonalOSEngine(tmp_path)

    class Calendar:
        def list_calendar_events(self):
            return [{"id": "cal-1", "title": "Raft review", "start_iso": "2026-12-08T10:00:00+07:00", "notes": "Compare leader election notes"}]

    class Research:
        def list_research_sessions(self, *, limit: int = 20):
            return [{"id": "res-1", "topic": "Raft consensus", "status": "completed", "stage": "done", "updated_at": "2026-12-07"}]

    class GoogleCalendar:
        def list_selected_calendar_events(self):
            return {"events": [{"id": "google-cal-1", "title": "Raft project sync", "start_iso": "2026-12-09T11:00:00+07:00", "account_key": "college_workspace"}]}

    class Artifacts:
        class Store:
            def search(self, *, query: str, limit: int, offset: int):
                record = SimpleNamespace(
                    id="artifact-raft",
                    filename="Raft Architecture.pdf",
                    format=SimpleNamespace(value="pdf"),
                    conversation_id="conv-1",
                    turn_id="turn-1",
                    version=2,
                    parent_id=None,
                    size_bytes=2048,
                    created_at=datetime(2026, 12, 7),
                )
                return [record], 1

        store = Store()

    result = personal_os.unified_search(
        "raft",
        proactive_engine=Calendar(),
        web_intel=Research(),
        google_workspace=GoogleCalendar(),
        artifact_service=Artifacts(),
        mode="exact",
    )
    source_types = {hit["source_type"] for hit in result["hits"]}
    assert {"calendar_event", "google_calendar_event", "web_research_session", "artifact"} <= source_types
    artifact = next(hit for hit in result["hits"] if hit["source_type"] == "artifact")
    assert artifact["artifact_id"] == "artifact-raft"
    assert artifact["format"] == "pdf"


def test_chat_attachment_analysis_transcribes_audio_and_samples_video(monkeypatch) -> None:
    async def fake_transcribe(_raw_bytes: bytes, *_args: Any) -> dict[str, Any]:
        return {"ok": True, "text": "Turn left at the next street.", "engine": "test_voice"}

    async def fake_extract(_raw_bytes: bytes) -> dict[str, Any]:
        return {
            "ok": True,
            "duration_sec": 12.0,
            "frames": [(0.0, b"jpeg-frame-1"), (6.0, b"jpeg-frame-2")],
            "transcript": "The recipe uses garlic.",
            "has_audio": True,
        }

    async def fake_vision(*args, **kwargs) -> str:
        assert "0.0s, 6.0s" in args[3]
        assert len(kwargs["additional_images"]) == 1
        return "A cooking scene with visible ingredient labels."

    monkeypatch.setattr(friday_chat, "_transcribe_uploaded_audio", fake_transcribe)
    monkeypatch.setattr(friday_chat, "_inspect_uploaded_video", fake_extract)
    monkeypatch.setattr(friday_chat, "_inspect_inline_with_router", fake_vision)
    audio = base64.b64encode(b"audio bytes").decode("ascii")
    video = base64.b64encode(b"video bytes").decode("ascii")

    result = asyncio.run(friday_chat._analyze_attachments(
        [
            {"name": "directions.mp3", "mime_type": "audio/mpeg", "data_base64": audio},
            {"name": "recipe.mp4", "mime_type": "video/mp4", "data_base64": video},
        ],
        "Summarize the files",
    ))

    assert "Turn left at the next street." in result
    assert "Speech transcript (Voice engine; test_voice)" in result
    assert "Visual observations (sampled frames)" in result
    assert "A cooking scene" in result
    assert "The recipe uses garlic." in result


def test_uploaded_video_extraction_is_bounded_and_never_persists_media(monkeypatch) -> None:
    from voice_engine import transcribe_audio
    import voice_engine

    monkeypatch.setattr(friday_chat.shutil, "which", lambda binary: f"/fake/{binary}")

    async def fake_run(binary: str, arguments: list[str], raw_bytes: bytes, *, timeout: float):
        if binary.endswith("ffprobe"):
            return b'{"format":{"duration":"12"},"streams":[{"codec_type":"video"},{"codec_type":"audio"}]}', ""
        if "image2pipe" in arguments:
            return b"jpeg-frame", ""
        return b"RIFF-audio", ""

    async def fake_transcribe(_audio: bytes, *, lang: str):
        return {"ok": True, "text": "A short spoken line."}

    monkeypatch.setattr(friday_chat, "_run_media_process", fake_run)
    monkeypatch.setattr(voice_engine, "transcribe_audio", fake_transcribe)
    extracted = asyncio.run(friday_chat._inspect_uploaded_video(b"uploaded-video-bytes"))

    assert extracted["ok"] is True
    assert extracted["duration_sec"] == 12
    assert len(extracted["frames"]) == 3
    assert extracted["transcript"] == "A short spoken line."
    assert extracted["has_audio"] is True


def test_uploaded_video_rejects_long_clips(monkeypatch) -> None:
    monkeypatch.setattr(friday_chat.shutil, "which", lambda binary: f"/fake/{binary}")

    async def fake_probe(_binary: str, _arguments: list[str], _raw_bytes: bytes, *, timeout: float):
        return b'{"format":{"duration":"181"},"streams":[{"codec_type":"video"}]}', ""

    monkeypatch.setattr(friday_chat, "_run_media_process", fake_probe)
    extracted = asyncio.run(friday_chat._inspect_uploaded_video(b"uploaded-video-bytes"))
    assert extracted["ok"] is False
    assert "longer than 3 minutes" in extracted["error"]


def test_media_link_analysis_reports_public_text_without_claiming_a_transcript(monkeypatch) -> None:
    getenv = media_engine.os.getenv

    def without_test_stub(name: str, default: Any = None):
        return None if name == "PYTEST_CURRENT_TEST" else getenv(name, default)

    monkeypatch.setattr(media_engine.os, "getenv", without_test_stub)
    monkeypatch.setattr(security, "validate_public_url", lambda url, **kwargs: (True, url))

    class PublicPage:
        async def fetch_url(self, url: str, *, allow_browser_escalation: bool, max_chars: int):
            return {"ok": True, "title": "Video title", "description": "Creator's public summary.", "text": "Publicly visible page text."}

    result = asyncio.run(media_engine.analyze_media("https://example.com/watch", web_intel=PublicPage()))
    assert result["title"] == "Video title"
    assert result["transcript_excerpt"] == ""
    assert result["actual_retrieved_media"] is False
    assert result["evidence_completeness"] == "accessible_text"
    assert "Publicly visible page text." in result["analysis"]


def test_shared_content_resolution_uses_guarded_browser_escalation(monkeypatch) -> None:
    monkeypatch.setattr(security, "validate_public_url", lambda url, **kwargs: (True, url))
    calls: list[bool] = []

    class BrowserCapableWebIntel:
        async def fetch_url(self, url: str, *, allow_browser_escalation: bool, max_chars: int):
            calls.append(allow_browser_escalation)
            return {"ok": True, "final_url": url, "title": "Dynamic article", "text": "Rendered article text.", "description": "Public summary"}

    result = asyncio.run(resolve_shared_content_url("https://example.com/article", web_intel=BrowserCapableWebIntel()))
    assert calls == [True]
    assert result["evidence_completeness"] == "accessible_text"
    assert result["text_excerpt"] == "Rendered article text."


def test_friday_exposes_personal_search_and_explicit_save_tools() -> None:
    names = {schema["function"]["name"] for schema in FRIDAY_TOOL_SCHEMAS}
    search = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "search my chats for raft consensus", False)
    artifact_search = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "find my artifacts about raft", False)
    save = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "save this link for later https://example.com/raft", False)
    gmail = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "search Gmail for raft assignment", False)
    assert "search_second_brain" in {tool["function"]["name"] for tool in search}
    assert "search_second_brain" in {tool["function"]["name"] for tool in artifact_search}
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
