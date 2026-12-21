from __future__ import annotations

import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from learning_engine import SelfLearningEngine
from friday_tools import execute_friday_tool
from snapshot_store import SnapshotStore
from friday_chat import _build_system_prompt, _record_turn_learning
from api.schemas import ChatMessageItem
from temporal_context import (
    configured_timezone,
    format_current_temporal_context,
    format_message_timeline,
    parse_timestamp,
    relative_time_expression,
    resolve_relative_date,
)


def _epoch_ms(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp() * 1000)


def test_temporal_language_uses_calendar_days_and_timezone_boundaries() -> None:
    now = datetime.fromisoformat("2026-12-09T00:05:00+07:00")
    assert relative_time_expression("2026-12-08T23:50:00+07:00", now) == "kemarin malam"
    assert relative_time_expression("2026-12-07T12:00:00+07:00", now) == "dua hari lalu"
    assert relative_time_expression("2026-11-30T12:00:00+07:00", datetime.fromisoformat("2026-12-07T12:00:00+07:00")) == "minggu lalu"
    assert relative_time_expression("2026-11-05T12:00:00+07:00", datetime.fromisoformat("2026-12-07T12:00:00+07:00")) == "bulan lalu"
    # A long same-day interval is still today; a short interval across midnight is yesterday.
    assert relative_time_expression("2026-12-09T01:00:00+07:00", datetime.fromisoformat("2026-12-09T23:30:00+07:00")) == "tadi pagi"
    assert relative_time_expression("2026-12-08T23:58:00+07:00", datetime.fromisoformat("2026-12-09T00:02:00+07:00")) == "kemarin malam"


def test_relative_date_is_anchored_to_original_message_time() -> None:
    monday = "2026-12-07T10:30:00+07:00"
    resolved = resolve_relative_date("Besok ada kuliah", monday)
    assert resolved == {
        "date": "2026-12-08",
        "date_end": "2026-12-08",
        "precision": "day",
        "expression": "besok",
        "anchor": monday,
    }
    assert resolve_relative_date("last week I started class", monday) == {
        "date": "2026-11-30",
        "date_end": "2026-12-06",
        "precision": "week",
        "expression": "last week",
        "anchor": monday,
    }
    assert resolve_relative_date("dua bulan lalu", monday) == {
        "date": "2026-10-01",
        "date_end": "2026-10-31",
        "precision": "month",
        "expression": "dua bulan lalu",
        "anchor": monday,
    }
    assert resolve_relative_date("besok ada kuliah", None) is None
    assert resolve_relative_date("besok ada kuliah", "2026-12-07T10:30:00") is None


def test_timezone_is_injectable_and_invalid_names_fall_back() -> None:
    local = parse_timestamp("2026-12-07T23:30:00Z", "Asia/Jakarta")
    los_angeles = parse_timestamp("2026-12-07T23:30:00Z", "America/Los_Angeles")
    assert local and local.date().isoformat() == "2026-12-08"
    assert los_angeles and los_angeles.date().isoformat() == "2026-12-07"
    assert configured_timezone("Definitely/Not_A_Zone")[0] == "Asia/Jakarta"
    context = format_current_temporal_context(datetime.fromisoformat("2026-12-07T12:00:00+07:00"))
    assert "Senin, 7 Desember 2026" in context
    assert "Asia/Jakarta" in context


def test_timeline_never_calls_monday_wednesday_kemarin_or_tadi() -> None:
    messages = [
        {"role": "user", "id": "monday", "content": "Gw mau coba provider AI baru", "created_at_ms": _epoch_ms("2026-12-07T10:00:00+07:00")},
        {"role": "assistant", "id": "reply", "content": "Oke", "created_at_ms": _epoch_ms("2026-12-07T10:01:00+07:00")},
    ]
    timeline = format_message_timeline(messages, datetime.fromisoformat("2026-12-09T10:00:00+07:00"))
    timeline_rows = "\n".join(timeline.splitlines()[1:])
    assert "dua hari lalu" in timeline_rows
    assert "kemarin" not in timeline_rows
    assert "tadi" not in timeline_rows


def test_chat_message_schema_preserves_id_and_original_timestamp() -> None:
    message = ChatMessageItem.model_validate(
        {
            "role": "user",
            "content": "Besok ada kuliah",
            "id": "message-123",
            "created_at_ms": _epoch_ms("2026-12-07T10:00:00+07:00"),
        }
    )
    assert message.id == "message-123"
    assert message.created_at_ms == _epoch_ms("2026-12-07T10:00:00+07:00")


def test_chat_api_preserves_message_timestamps_and_stable_thread_id(tmp_path: Path, monkeypatch) -> None:
    friday_api = pytest.importorskip("friday_api")
    captured: dict[str, object] = {}

    async def fake_stream(**kwargs):
        captured.update(kwargs)
        yield "done", {"full_text": "Synthetic acceptance response", "usage": {}}

    monkeypatch.setattr(friday_api, "stream_friday_chat", fake_stream)
    app = friday_api.create_app(workspace_dir=tmp_path, live_mode=False)
    client = TestClient(app)
    stamp = _epoch_ms("2026-12-07T10:00:00+07:00")
    response = client.post(
        "/api/chat/stream",
        json={
            "messages": [{"role": "user", "content": "Besok ada kuliah", "id": "m-1", "created_at_ms": stamp}],
            "session_id": "runtime-session-1",
            "thread_id": "stable-thread-9",
            "max_model_calls": 1,
        },
    )
    assert response.status_code == 200
    assert captured["conversation_id"] == "stable-thread-9"
    assert captured["session_id"] == "runtime-session-1"
    messages = captured["messages"]
    assert messages[0]["id"] == "m-1"
    assert messages[0]["created_at_ms"] == stamp


def test_authenticated_memory_api_lists_episodes_and_restores_archived_facts(tmp_path: Path) -> None:
    friday_api = pytest.importorskip("friday_api")
    learner = SelfLearningEngine(tmp_path)
    fact = learner.add_personal_fact(fact="My favorite coding editor is VS Code", category="preference")
    learner.record_episode(
        user_message="Gw mau upgrade monitor ultrawide untuk coding dan AOI.",
        source_platform="web",
        conversation_id="episode-thread",
        message_id="episode-message",
        source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
    )
    client = TestClient(friday_api.create_app(workspace_dir=tmp_path, live_mode=False))
    assert client.delete(f"/api/learning/facts/{fact['id']}").status_code == 200
    archived = client.get("/api/learning/facts/archived")
    assert archived.status_code == 200
    assert archived.json()["facts"][0]["id"] == fact["id"]
    episodes = client.get("/api/learning/episodes")
    assert episodes.status_code == 200
    assert episodes.json()["episodes"][0]["conversation_id"] == "episode-thread"
    restored = client.post(f"/api/learning/facts/{fact['id']}/restore")
    assert restored.status_code == 200
    assert restored.json()["fact"]["status"] == "active"


def test_legacy_facts_remain_unknown_and_new_facts_keep_original_provenance(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    legacy = learner.add_personal_fact(fact="I use a RX 580 GPU", evidence="legacy import")
    assert legacy["first_mentioned_at"] is None
    assert legacy["event_time_start"] is None
    assert legacy["event_time_precision"] == "unknown"
    repeated_legacy = learner.add_personal_fact(
        fact="I use a RX 580 GPU",
        evidence="repeated in a timestamped message",
        source_platform="web",
        conversation_id="later-thread",
        message_id="later-message",
        source_timestamp=_epoch_ms("2026-12-09T10:00:00+07:00"),
    )
    assert repeated_legacy["first_mentioned_at"] is None
    assert repeated_legacy["source_platform"] == ""

    monday = _epoch_ms("2026-12-07T10:00:00+07:00")
    fact = learner.add_personal_fact(
        fact="My current GPU is RX 580",
        category="context",
        evidence="explicit chat statement",
        source_platform="web",
        conversation_id="chat-a",
        message_id="gpu-monday",
        source_timestamp=monday,
    )
    assert fact["first_mentioned_at"].startswith("2026-12-07T10:00:00")
    assert fact["conversation_id"] == "chat-a"
    assert fact["message_id"] == "gpu-monday"
    assert fact["event_time_start"] is None


def test_supersession_and_correction_are_distinct_and_stale_writes_fail(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    monday = _epoch_ms("2026-12-07T10:00:00+07:00")
    wednesday = _epoch_ms("2026-12-09T10:00:00+07:00")
    old = learner.add_personal_fact(
        fact="My current GPU is RX 580",
        category="context",
        source_platform="web",
        conversation_id="chat-a",
        message_id="gpu-first",
        source_timestamp=monday,
    )
    new = learner.correct_personal_fact(
        int(old["id"]),
        "My current GPU is RTX 2060",
        change_kind="supersession",
        source_platform="web",
        conversation_id="chat-b",
        message_id="gpu-upgrade",
        source_timestamp=wednesday,
        reason="explicit hardware upgrade",
    )
    assert learner.get_personal_fact(int(old["id"]))["status"] == "superseded"
    assert learner.get_personal_fact(int(old["id"]))["valid_to"].startswith("2026-12-09")
    assert new["valid_from"].startswith("2026-12-09")
    assert [f["id"] for f in learner.recall_personal_facts("current GPU")] == [new["id"]]
    history = learner.recall_personal_facts("which GPU before", mode="historical")
    assert any(f["id"] == old["id"] and f["status"] == "superseded" for f in history)

    with __import__("pytest").raises(ValueError, match="active fact"):
        learner.correct_personal_fact(int(old["id"]), "My current GPU is RTX 4070", change_kind="supersession")

    erroneous = learner.add_personal_fact(fact="My monitor model was Acer X27", category="context")
    corrected = learner.correct_personal_fact(
        int(erroneous["id"]),
        "My monitor model is Acer X27i",
        change_kind="correction",
        reason="the earlier model number was incorrect",
    )
    assert learner.get_personal_fact(int(erroneous["id"]))["status"] == "corrected"
    assert corrected["status"] == "active"
    assert all(f["id"] != erroneous["id"] for f in learner.recall_personal_facts("monitor model", mode="historical"))


def test_explicit_current_hardware_update_supersedes_one_unambiguous_fact(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    old = learner.add_personal_fact(fact="My current GPU is RX 580", category="context")
    updated = learner.extract_personal_facts_from_turn(
        user_message="I upgraded my GPU to RTX 2060.",
        source="chat:thread-hardware",
        source_platform="web",
        conversation_id="thread-hardware",
        message_id="gpu-upgrade-message",
        source_timestamp=_epoch_ms("2026-12-09T10:00:00+07:00"),
    )
    assert len(updated) == 1
    assert updated[0]["fact"] == "I upgraded my GPU to RTX 2060"
    assert learner.get_personal_fact(int(old["id"]))["status"] == "superseded"
    assert learner.recall_personal_facts("current GPU")[0]["id"] == updated[0]["id"]


def test_planned_or_ambiguous_hardware_change_does_not_supersede_current_facts(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    old = learner.add_personal_fact(fact="My current GPU is RX 580", category="context")
    planned = learner.extract_personal_facts_from_turn(
        user_message="I currently have plans to upgrade my GPU to an RTX 4070.",
        source="chat:thread-hardware",
    )
    assert learner.get_personal_fact(int(old["id"]))["status"] == "active"
    assert not any(item.get("category") == "context" and "RTX 4070" in item["fact"] for item in planned)

    second_old = learner.add_personal_fact(fact="My current GPU at my studio PC is GTX 1660", category="context")
    update = learner.extract_personal_facts_from_turn(
        user_message="I now use an RTX 2060 GPU.",
        source="chat:thread-hardware",
    )
    assert learner.get_personal_fact(int(old["id"]))["status"] == "active"
    assert learner.get_personal_fact(int(second_old["id"]))["status"] == "active"
    assert not any("RTX 2060" in item["fact"] and item.get("category") == "context" for item in update)


def test_conversation_activity_preserves_original_times_and_rejects_stale_writes(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    latest = learner.record_conversation_activity(
        conversation_id="stable-thread",
        source_platform="web",
        user_message_id="wednesday-user",
        user_message_timestamp="2026-12-09T10:00:00+07:00",
        friday_turn_id="wednesday-friday",
        friday_timestamp="2026-12-09T10:01:00+07:00",
    )
    assert latest is not None
    learner.record_conversation_activity(
        conversation_id="stable-thread",
        source_platform="telegram",
        user_message_id="stale-tuesday-user",
        user_message_timestamp="2026-12-08T10:00:00+07:00",
        friday_turn_id="late-tuesday-friday",
        friday_timestamp="2026-12-10T10:00:00+07:00",
    )
    # A timestamp-less retry may update neither the known user date nor its ID.
    activity = learner.record_conversation_activity(
        conversation_id="stable-thread",
        source_platform="web",
        user_message_id="unknown-retry",
        user_message_timestamp=None,
        friday_turn_id="newest-friday",
        friday_timestamp="2026-12-11T10:00:00+07:00",
    )
    assert activity is not None
    assert activity["source_platform"] == "web"
    assert activity["last_user_message_id"] == "wednesday-user"
    assert activity["last_user_message_at"].startswith("2026-12-09T03:00:00")
    assert activity["last_friday_turn_id"] == "newest-friday"
    assert activity["last_friday_interaction_at"].startswith("2026-12-11T03:00:00")


def test_completed_web_turn_records_episode_facts_activity_and_vector_document(tmp_path: Path) -> None:
    class VectorRecorder:
        def __init__(self) -> None:
            self.documents: list[dict[str, object]] = []

        def upsert_document(self, **document: object) -> None:
            self.documents.append(document)

    store = SnapshotStore(workspace_dir=tmp_path, live_mode=True)
    vector = VectorRecorder()
    source_timestamp = _epoch_ms("2026-12-09T10:00:00+07:00")
    _record_turn_learning(
        store,
        "I upgraded my GPU to RTX 2060 for my AOI coding setup.",
        "Got it, I will use that as your current GPU context.",
        [],
        session_id="provider-session",
        conversation_id="stable-browser-thread",
        source_platform="web",
        message_id="gpu-upgrade-message",
        source_timestamp=source_timestamp,
        turn_id="friday-turn-1",
        vector_engine=vector,
    )

    learner = SelfLearningEngine(tmp_path, auto_init=False)
    episodes = learner.recall_episodes("GPU RTX 2060 AOI", limit=3)
    facts = learner.recall_personal_facts("current GPU RTX 2060")
    activity = learner.get_conversation_activity("stable-browser-thread")
    assert episodes and episodes[0]["message_id"] == "gpu-upgrade-message"
    assert facts and facts[0]["message_id"] == "gpu-upgrade-message"
    assert activity and activity["last_user_message_id"] == "gpu-upgrade-message"
    assert activity["last_friday_turn_id"] == "friday-turn-1"
    assert any(doc.get("kind") == "personal_fact" for doc in vector.documents)


def test_prompt_uses_last_conversation_activity_without_relabeling_history(tmp_path: Path) -> None:
    (tmp_path / "brain").mkdir(parents=True)
    learner = SelfLearningEngine(tmp_path)
    learner.record_conversation_activity(
        conversation_id="returning-thread",
        source_platform="web",
        user_message_id="monday-user",
        user_message_timestamp="2026-12-07T10:00:00+07:00",
        friday_turn_id="monday-friday",
        friday_timestamp="2026-12-07T10:01:00+07:00",
    )
    prompt, _meta = _build_system_prompt(
        SnapshotStore(workspace_dir=tmp_path, live_mode=False),
        "Could you recap the current project?",
        True,
        False,
        False,
        False,
        False,
        conversation_id="returning-thread",
        temporal_now=datetime.fromisoformat("2026-12-09T10:00:00+07:00"),
    )
    assert "CONVERSATION CONTINUITY (activity metadata, not message history)" in prompt
    assert "Last Friday interaction: Mon 2026-12-07 10:01 WIB (dua hari lalu)" in prompt
    assert "Do not announce it by default" in prompt


def test_episode_storage_is_idempotent_linked_and_retrieved_across_conversations(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    monday = _epoch_ms("2026-12-07T10:00:00+07:00")
    tuesday = _epoch_ms("2026-12-08T11:00:00+07:00")
    first = learner.record_episode(
        user_message="Gw mau upgrade monitor ultrawide untuk setup coding.",
        source_platform="web",
        conversation_id="chat-monitor-a",
        message_id="monitor-monday",
        source_timestamp=monday,
    )
    duplicate = learner.record_episode(
        user_message="Gw mau upgrade monitor ultrawide untuk setup coding.",
        source_platform="web",
        conversation_id="chat-monitor-a",
        message_id="monitor-monday",
        source_timestamp=monday,
    )
    second = learner.record_episode(
        user_message="Budget monitor gw maksimal tiga juta untuk rencana upgrade ultrawide.",
        source_platform="web",
        conversation_id="chat-monitor-b",
        message_id="monitor-budget-tuesday",
        source_timestamp=tuesday,
    )
    assert first and duplicate and first["episode_id"] == duplicate["episode_id"]
    assert second and first["episode_id"] != second["episode_id"]
    recalled = learner.recall_episodes("monitor upgrade budget", limit=3, now=datetime.fromisoformat("2026-12-10T10:00:00+07:00"))
    assert len(recalled) == 2
    assert {episode["conversation_id"] for episode in recalled} == {"chat-monitor-a", "chat-monitor-b"}
    assert all(episode["source_timestamp_known"] for episode in recalled)
    assert any(episode["related"] for episode in recalled)


def test_generic_topic_overlap_does_not_link_unrelated_episodes(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    first = learner.record_episode(
        user_message="I am planning a coding project with an upcoming deadline for my current assignment.",
        source_platform="web",
        conversation_id="unrelated-class-a",
        message_id="assignment-a",
        source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
    )
    second = learner.record_episode(
        user_message="I have a separate coding project and a deadline for my other assignment.",
        source_platform="web",
        conversation_id="unrelated-class-b",
        message_id="assignment-b",
        source_timestamp=_epoch_ms("2026-12-08T10:00:00+07:00"),
    )
    assert first and second
    assert learner.recall_episodes("coding project assignment deadline", limit=3)[0]["related"] == []


def test_episode_fts_migration_recalls_historical_items_past_recent_row_window(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    learner.ensure_schema()
    with learner._connect() as conn:
        conn.execute("DROP TRIGGER IF EXISTS episodes_fts_insert")
        conn.execute("DROP TRIGGER IF EXISTS episodes_fts_delete")
        conn.execute("DROP TRIGGER IF EXISTS episodes_fts_update")
        conn.execute("DROP TABLE episodes_fts")
        conn.execute("ALTER TABLE episodes DROP COLUMN event_date_end")
        conn.execute("DELETE FROM cognitive_migrations WHERE migration_key='episodes_fts_backfill_v1'")
        conn.execute(
            """
            INSERT INTO episodes (
                episode_id, episode_key, source_platform, conversation_id, message_id,
                source_timestamp, topic, entities_json, summary, created_at, updated_at
            ) VALUES (?, ?, 'web', 'old-room', 'old-message', ?, ?, ?, ?, ?, ?)
            """,
            (
                "old-sagara-episode",
                "old-sagara-key",
                "2020-01-02T10:00:00+07:00",
                "sagara coding model",
                '["sagara", "coding", "model"]',
                "I plan to try model Sagara for coding.",
                "2020-01-02T10:00:00+07:00",
                "2020-01-02T10:00:00+07:00",
            ),
        )
        conn.executemany(
            """
            INSERT INTO episodes (
                episode_id, episode_key, source_platform, conversation_id, message_id,
                source_timestamp, topic, summary, created_at, updated_at
            ) VALUES (?, ?, 'web', 'recent-room', ?, ?, 'unrelated', ?, ?, ?)
            """,
            [
                (
                    f"recent-{index}",
                    f"recent-key-{index}",
                    f"recent-message-{index}",
                    "2026-12-07T10:00:00+07:00",
                    f"Unrelated note number {index}",
                    "2026-12-07T10:00:00+07:00",
                    "2026-12-07T10:00:00+07:00",
                )
                for index in range(305)
            ],
        )
        conn.commit()

    migrated = SelfLearningEngine(tmp_path, auto_init=False)
    migrated.ensure_schema()
    recalled = migrated.recall_episodes("Sagara coding model", limit=3)
    assert any(item["episode_id"] == "old-sagara-episode" for item in recalled)

    appended = migrated.record_episode(
        user_message="I started testing model Sagara for coding and AOI tools.",
        source_platform="web",
        conversation_id="new-room",
        message_id="new-sagara-message",
        source_timestamp=_epoch_ms("2026-12-07T11:00:00+07:00"),
    )
    assert appended is not None
    after_trigger_write = migrated.recall_episodes("Sagara coding model", limit=3)
    assert any(item["episode_id"] == appended["episode_id"] for item in after_trigger_write)


def test_prompt_marks_old_conversation_as_prior_context_not_current_chat(tmp_path: Path) -> None:
    (tmp_path / "brain").mkdir(parents=True)
    learner = SelfLearningEngine(tmp_path)
    learner.record_episode(
        user_message="Gw mau coba provider AI baru untuk coding dan proyek AOI.",
        source_platform="web",
        conversation_id="monday-thread",
        message_id="monday-provider",
        source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
    )
    old_message = {
        "role": "user",
        "id": "monday-provider",
        "content": "Gw mau coba provider AI baru untuk coding dan proyek AOI.",
        "created_at_ms": _epoch_ms("2026-12-07T10:00:00+07:00"),
    }
    prompt, _meta = _build_system_prompt(
        SnapshotStore(workspace_dir=tmp_path, live_mode=False),
        "Worth it coba provider AI untuk coding AOI?",
        True,
        False,
        False,
        False,
        False,
        conversation_messages=[old_message],
        temporal_now=datetime.fromisoformat("2026-12-09T10:00:00+07:00"),
    )
    assert "MESSAGE TIMELINE" in prompt
    assert "dua hari lalu" in prompt
    assert "TEMPORAL MEMORY CONTEXT" in prompt
    assert "historical evidence" in prompt.casefold()
    assert "Gw mau coba provider AI baru" in prompt


def test_future_deadline_anchor_expires_without_claiming_completion(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    learner.record_episode(
        user_message="Besok deadline tugas algoritma yang belum selesai.",
        source_platform="web",
        conversation_id="class-chat",
        message_id="deadline-monday",
        source_timestamp=_epoch_ms("2026-12-07T09:00:00+07:00"),
    )
    recalled = learner.recall_episodes(
        "deadline tugas algoritma",
        now=datetime.fromisoformat("2026-12-09T10:00:00+07:00"),
    )
    assert recalled[0]["event_date"] == "2026-12-08"
    assert recalled[0]["event_date_end"] == "2026-12-08"
    assert recalled[0]["task_temporal_status"] == "past; completion unknown"


def test_month_level_commitment_keeps_range_uncertainty(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    learner.record_episode(
        user_message="Dua bulan lagi deadline tugas coding kuliah yang belum selesai.",
        source_platform="web",
        conversation_id="month-range",
        message_id="month-task",
        source_timestamp=_epoch_ms("2026-12-07T09:00:00+07:00"),
    )
    recalled = learner.recall_episodes(
        "proyek coding kuliah",
        now=datetime.fromisoformat("2027-01-15T10:00:00+07:00"),
    )
    assert recalled[0]["event_date"] == "2027-02-01"
    assert recalled[0]["event_date_end"] == "2027-02-28"
    assert recalled[0]["event_date_precision"] == "month"
    assert recalled[0]["task_temporal_status"] == "upcoming"


def test_episode_date_queries_separate_discussion_time_from_event_time(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    monday = _epoch_ms("2026-12-07T09:00:00+07:00")
    tuesday = _epoch_ms("2026-12-08T09:00:00+07:00")
    old_discussion = learner.record_episode(
        user_message="I decided to test Sagara model for coding tasks in my AOI project.",
        source_platform="web",
        conversation_id="sagara-monday",
        message_id="sagara-discussion-monday",
        source_timestamp=monday,
    )
    recent_discussion = learner.record_episode(
        user_message="I decided to test Sagara model for coding tasks in my coursework.",
        source_platform="web",
        conversation_id="sagara-tuesday",
        message_id="sagara-discussion-tuesday",
        source_timestamp=tuesday,
    )
    due_tuesday = learner.record_episode(
        user_message="Besok deadline tugas Sagara project yang belum selesai.",
        source_platform="web",
        conversation_id="sagara-deadline-monday",
        message_id="sagara-deadline-tuesday",
        source_timestamp=monday,
    )
    due_wednesday = learner.record_episode(
        user_message="Besok deadline tugas Sagara project yang masih perlu dicek.",
        source_platform="web",
        conversation_id="sagara-deadline-tuesday",
        message_id="sagara-deadline-wednesday",
        source_timestamp=tuesday,
    )
    assert old_discussion and recent_discussion and due_tuesday and due_wednesday

    now = datetime.fromisoformat("2026-12-09T10:00:00+07:00")
    discussed_two_days_ago = learner.recall_episodes(
        "What did we discuss two days ago about Sagara coding?",
        limit=5,
        now=now,
    )
    assert discussed_two_days_ago[0]["episode_id"] == old_discussion["episode_id"]
    assert all(item["episode_id"] != recent_discussion["episode_id"] for item in discussed_two_days_ago)

    deadline_yesterday = learner.recall_episodes(
        "What Sagara assignment deadline was kemarin?",
        limit=5,
        now=now,
    )
    assert [item["episode_id"] for item in deadline_yesterday] == [due_tuesday["episode_id"]]


def test_memory_archive_restore_and_sensitive_tier_policy(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    fact = learner.add_personal_fact(fact="My favorite coding editor is VS Code", category="preference")
    assert learner.archive_personal_fact(int(fact["id"])) is True
    assert learner.list_personal_facts() == []
    assert learner.list_archived_personal_facts()[0]["id"] == fact["id"]
    assert learner.restore_personal_fact(int(fact["id"])) is True
    assert learner.list_personal_facts()[0]["id"] == fact["id"]

    sensitive = learner.add_personal_fact(fact="My medical diagnosis is example condition", category="context")
    assert sensitive["tier"] == 1
    assert sensitive["sensitivity"] == "sensitive"


def test_hypothetical_and_quoted_user_text_is_not_promoted_to_durable_memory(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    assert learner.record_episode(
        user_message="What if I upgrade my GPU to an RTX 4070 next month?",
        source_platform="web",
        conversation_id="hypothetical-thread",
        message_id="hypothetical-message",
        source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
    ) is None
    assert learner.record_episode(
        user_message='Rewrite this sentence: "I plan to buy an ultrawide monitor for my office."',
        source_platform="web",
        conversation_id="quoted-thread",
        message_id="quoted-message",
        source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
    ) is None
    assert learner.extract_personal_facts_from_turn(
        user_message="I prefer 'VS Code' over Sublime Text.",
        source="chat:quoted-preference",
    ) == []
    assert learner.list_episodes() == []
    assert learner.list_personal_facts() == []


def test_legacy_sensitive_fact_gets_protected_tier_without_content_rewrite(tmp_path: Path) -> None:
    db_path = tmp_path / "memory" / "aoi_learning.db"
    db_path.parent.mkdir(parents=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "CREATE TABLE personal_facts (id INTEGER PRIMARY KEY, dedup_key TEXT UNIQUE NOT NULL, category TEXT NOT NULL DEFAULT 'context', fact TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '', confidence REAL NOT NULL DEFAULT 0.8, times_recalled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
    )
    conn.execute(
        "INSERT INTO personal_facts(id, dedup_key, fact, created_at, updated_at) VALUES(1, 'legacy-sensitive', ?, '2025-01-01', '2025-01-02')",
        ("My medical diagnosis is example condition",),
    )
    conn.commit()
    conn.close()

    fact = SelfLearningEngine(tmp_path).get_personal_fact(1)
    assert fact["tier"] == 1
    assert fact["sensitivity"] == "sensitive"
    assert fact["fact"] == "My medical diagnosis is example condition"


def test_memory_tool_requires_current_user_intent_and_cannot_change_tier_one(tmp_path: Path) -> None:
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    no_intent = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "create_fact", "fact": "My favorite editor is VS Code"},
                store,
            )
        )
    )
    assert no_intent["ok"] is False
    assert "direct save/remember request" in no_intent["error"]

    for non_request in (
        "What did I ask you to remember about my editor?",
        "Don't remember that I prefer VS Code.",
    ):
        denied_create = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "manage_friday_memory",
                    {"action": "create_fact", "fact": "My favorite editor is VS Code"},
                    store,
                    user_message=non_request,
                )
            )
        )
        assert denied_create["ok"] is False

    created = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "create_fact", "fact": "My favorite editor is VS Code", "category": "preference"},
                store,
                user_message="Please remember my favorite editor is VS Code.",
                conversation_id="thread-1",
                source_message_id="message-1",
                source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
                source_platform="web",
            )
        )
    )
    assert created["ok"] is True
    fact_id = created["fact"]["id"]

    denied_archive = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "archive_fact", "fact_id": fact_id},
                store,
                user_message="What editor did I mention?",
            )
        )
    )
    assert denied_archive["ok"] is False
    assert "explicit current user request" in denied_archive["error"]

    for non_request in (
        "Should I forget that editor preference?",
        "What did I ask you to forget about my editor?",
    ):
        denied_archive = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "manage_friday_memory",
                    {"action": "archive_fact", "fact_id": fact_id},
                    store,
                    user_message=non_request,
                )
            )
        )
        assert denied_archive["ok"] is False

    archived = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "archive_fact", "fact_id": fact_id},
                store,
                user_message="Forget that editor preference from memory.",
            )
        )
    )
    assert archived["ok"] is True
    restored = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "restore_fact", "fact_id": fact_id},
                store,
                user_message="Please restore that editor preference.",
            )
        )
    )
    assert restored["ok"] is True

    gpu = SelfLearningEngine(tmp_path).add_personal_fact(
        fact="My current GPU is RX 580",
        category="context",
    )
    denied_planned_update = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "supersede_fact", "fact_id": int(gpu["id"]), "fact": "My current GPU is RTX 4070"},
                store,
                user_message="Should I upgrade my GPU to RTX 4070?",
            )
        )
    )
    assert denied_planned_update["ok"] is False

    sensitive = SelfLearningEngine(tmp_path).add_personal_fact(
        fact="My medical diagnosis is example condition",
        category="context",
    )
    denied_sensitive = json.loads(
        asyncio.run(
            execute_friday_tool(
                "manage_friday_memory",
                {"action": "archive_fact", "fact_id": int(sensitive["id"])},
                store,
                user_message="Forget that sensitive memory.",
            )
        )
    )
    assert denied_sensitive["ok"] is False
    assert "Tier 1" in denied_sensitive["error"]


def test_concurrent_duplicate_episode_writes_are_safe(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)
    learner.ensure_schema()

    def write_one(_index: int) -> str | None:
        result = SelfLearningEngine(tmp_path, auto_init=False).record_episode(
            user_message="I plan to upgrade my monitor for a new coding project.",
            source_platform="web",
            conversation_id="same-thread",
            message_id="same-message",
            source_timestamp=_epoch_ms("2026-12-07T10:00:00+07:00"),
        )
        return result["episode_id"] if result else None

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(write_one, range(12)))
    assert len(set(ids)) == 1
    with learner._connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM episodes WHERE message_id='same-message'").fetchone()[0] == 1
