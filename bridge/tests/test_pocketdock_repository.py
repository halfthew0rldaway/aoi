from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx

from ops_engine import OpsEngine
from pocketdock_repository import PocketDockRepository
from snapshot_store import SnapshotStore


def test_live_fallback_uses_persistent_ops_task_store(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path, live_mode=True)
    ops = OpsEngine(tmp_path)
    task = {"id": "task-1", "title": "Capstone", "statusName": "TODO", "updatedAt": 10}
    ops.upsert_pocketdock_tasks([task])
    repository = PocketDockRepository(
        base_url="http://127.0.0.1:1",
        api_key="",
        store=store,
        ops_engine=ops,
        live_mode=True,
    )

    result = asyncio.run(repository.list_tasks())

    assert result["reachable"] is False
    assert result["tasks"][0]["title"] == "Capstone"


def test_remote_push_returns_authoritative_remote_tasks(tmp_path: Path) -> None:
    store = SnapshotStore(tmp_path, live_mode=True)
    ops = OpsEngine(tmp_path)
    remote_state: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            remote_state.extend(json.loads(request.content)["tasks"])
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(200, json={"tasks": remote_state})

    transport = httpx.MockTransport(handler)
    repository = PocketDockRepository(
        base_url="https://pocketdock.test",
        api_key="secret",
        store=store,
        ops_engine=ops,
        live_mode=True,
        transport=transport,
    )

    result = asyncio.run(
        repository.push_tasks([{"id": "remote-task", "title": "Exam"}])
    )

    assert result["reachable"] is True
    assert result["applied"] == 1
    assert result["tasks"][0]["title"] == "Exam"
