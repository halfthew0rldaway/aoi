from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import ops_engine
from learning_engine import SelfLearningEngine
from ops_engine import OpsEngine


class _TelegramResponse:
    status_code = 200

    def json(self) -> dict[str, Any]:
        return {
            "result": [
                {
                    "update_id": 170,
                    "message": {
                        "message_id": 81,
                        "date": 1796637600,
                        "chat": {"id": 777, "type": "private"},
                        "from": {"id": 777, "is_bot": False},
                        "text": "I am working on the AOI memory project and the deadline is tomorrow.",
                    },
                }
            ]
        }


class _TelegramClient:
    calls = 0

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        pass

    async def __aenter__(self) -> "_TelegramClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    async def get(self, *_args: Any, **_kwargs: Any) -> _TelegramResponse:
        type(self).calls += 1
        return _TelegramResponse()


class _SecondBrain:
    def __init__(self) -> None:
        self.notes: list[dict[str, Any]] = []

    def upsert_note(self, **kwargs: Any) -> None:
        self.notes.append(kwargs)


def test_direct_telegram_text_becomes_provenance_preserving_episode(
    tmp_path: Path,
    monkeypatch,
) -> None:
    real_getenv = os.getenv

    def getenv_without_pytest(key: str, default: Any = None) -> Any:
        if key == "PYTEST_CURRENT_TEST":
            return None
        return real_getenv(key, default)

    monkeypatch.setattr(ops_engine.os, "getenv", getenv_without_pytest)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "outbound-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "777")
    monkeypatch.setenv("AOI_TELEGRAM_INBOUND_TOKEN", "inbound-token")
    monkeypatch.setattr(ops_engine.httpx, "AsyncClient", _TelegramClient)

    second_brain = _SecondBrain()
    result = asyncio.run(OpsEngine(tmp_path).sync_telegram_inbound(second_brain=second_brain))
    assert result["ingested_count"] == 1
    assert len(second_brain.notes) == 1

    learner = SelfLearningEngine(tmp_path)
    episodes = learner.list_episodes()
    assert episodes[0]["source_platform"] == "telegram"
    assert episodes[0]["conversation_id"] == "telegram:777"
    assert episodes[0]["message_id"] == "81"
    assert episodes[0]["source_timestamp"] == "2026-12-07T17:00:00+07:00"
    activity = learner.get_conversation_activity("telegram:777")
    assert activity is not None
    assert activity["last_user_message_id"] == "81"
    assert activity["last_friday_interaction_at"] == ""


def test_direct_telegram_memory_sync_requires_configured_owner_chat(
    tmp_path: Path,
    monkeypatch,
) -> None:
    real_getenv = os.getenv

    def getenv_without_pytest(key: str, default: Any = None) -> Any:
        if key == "PYTEST_CURRENT_TEST":
            return None
        return real_getenv(key, default)

    monkeypatch.setattr(ops_engine.os, "getenv", getenv_without_pytest)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "outbound-token")
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    monkeypatch.setenv("AOI_TELEGRAM_INBOUND_TOKEN", "inbound-token")
    monkeypatch.setattr(ops_engine.httpx, "AsyncClient", _TelegramClient)
    _TelegramClient.calls = 0

    second_brain = _SecondBrain()
    result = asyncio.run(OpsEngine(tmp_path).sync_telegram_inbound(second_brain=second_brain))
    assert result["ingested_count"] == 0
    assert second_brain.notes == []
    assert _TelegramClient.calls == 0


def test_telegram_group_message_is_not_promoted_to_owner_memory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    real_getenv = os.getenv

    def getenv_without_pytest(key: str, default: Any = None) -> Any:
        if key == "PYTEST_CURRENT_TEST":
            return None
        return real_getenv(key, default)

    monkeypatch.setattr(ops_engine.os, "getenv", getenv_without_pytest)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "outbound-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "777")
    monkeypatch.setenv("AOI_TELEGRAM_INBOUND_TOKEN", "inbound-token")
    monkeypatch.setattr(ops_engine.httpx, "AsyncClient", _TelegramClient)
    monkeypatch.setattr(
        _TelegramResponse,
        "json",
        lambda _self: {
            "result": [
                {
                    "update_id": 171,
                    "message": {
                        "message_id": 82,
                        "date": 1796637601,
                        "chat": {"id": 777, "type": "supergroup"},
                        "from": {"id": 888, "is_bot": False},
                        "text": "I am working on the AOI memory project and the deadline is tomorrow.",
                    },
                }
            ]
        },
    )

    second_brain = _SecondBrain()
    result = asyncio.run(OpsEngine(tmp_path).sync_telegram_inbound(second_brain=second_brain))
    assert result["ingested_count"] == 0
    assert second_brain.notes == []
    assert SelfLearningEngine(tmp_path).list_episodes() == []
