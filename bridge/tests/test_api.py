from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _seed_workspace(
    tmp_path: Path,
    *,
    include_runtime_caches: bool = False,
) -> Path:
    ws = tmp_path / "friday-suite"
    (ws / "brain").mkdir(parents=True)
    (ws / "config").mkdir(parents=True)
    (ws / "memory").mkdir(parents=True)
    (ws / "skills" / "windows-pc").mkdir(parents=True)

    (ws / "brain" / "friday_mood.json").write_text(
        json.dumps(
            {
                "updated_at": "2026-11-27T04:00:00Z",
                "mood_key": "focused",
                "mood_name": "Focused Sentinel",
                "vibe": "calm",
                "loyalty_core": "prime",
                "intelligence_index": 94,
            }
        ),
        encoding="utf-8",
    )

    (ws / "config" / "profile.json").write_text(
        json.dumps(
            {
                "$schema": "friday-profile-v1",
                "version": "1.0",
                "last_updated": "2026-11-27",
                "user": {
                    "name": "Bleu",
                    "metrics": {"focus_hours": 6.5},
                    "career": {"schedule": "hybrid", "workplace": "Cikarang"},
                    "automation_triggers": ["kulon_sync"],
                },
            }
        ),
        encoding="utf-8",
    )

    (ws / "memory" / "learning-journey.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-11-27T01:00:00Z",
                "type": "insight",
                "title": "Tailscale ACL verified",
                "details": "Only tailnet peers reach 18890.",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    (ws / "brain" / "DREAMS.md").write_text(
        "# 2026-11-27\n- Consolidate causal graph telemetry\n- Keep monochrome discipline\n",
        encoding="utf-8",
    )

    (ws / "skills" / "windows-pc" / "SKILL.md").write_text(
        "---\nname: windows-pc\ndescription: Allowlisted remote control for DESKTOP-8M96RAT\n---\nBody\n",
        encoding="utf-8",
    )

    db_path = ws / "memory" / "hermes_memory.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT,
                category TEXT,
                lesson TEXT UNIQUE
            );
            CREATE VIRTUAL TABLE rules_fts USING fts5(category, lesson);
            CREATE TABLE causal_edges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cause TEXT NOT NULL,
                relation TEXT NOT NULL,
                effect TEXT NOT NULL,
                confidence REAL DEFAULT 0.8,
                evidence_count INTEGER DEFAULT 1,
                updated_at TEXT,
                UNIQUE(cause, effect)
            );
            """
        )
        rules = [
            (1, "2026-11-26T10:00:00Z", "gaming", "Dota-2 7.42 patch shifts offlane tempo"),
            (2, "2026-11-26T12:00:00Z", "infra", "VPS port 18890 binds strictly to Tailscale"),
            (3, "2026-11-26T14:00:00Z", "campus", "Pekayon to Cikarang rain increases commute by 25m"),
        ]
        for rid, ts, cat, lesson in rules:
            conn.execute(
                "INSERT INTO rules (id, timestamp, category, lesson) VALUES (?, ?, ?, ?)",
                (rid, ts, cat, lesson),
            )
            conn.execute(
                "INSERT INTO rules_fts (rowid, category, lesson) VALUES (?, ?, ?)",
                (rid, cat, lesson),
            )
        edges = [
            ("rain_cikarang", "delays", "morning_commute", 0.9, 4, "2026-11-26T14:00:00Z"),
            ("morning_commute", "reduces", "deep_work_window", 0.85, 3, "2026-11-26T14:05:00Z"),
            ("dota_patch", "triggers", "meta_review", 0.78, 2, "2026-11-26T15:00:00Z"),
        ]
        for cause, rel, effect, conf, ev, updated in edges:
            conn.execute(
                """
                INSERT INTO causal_edges (cause, relation, effect, confidence, evidence_count, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cause, rel, effect, conf, ev, updated),
            )
        conn.commit()
    finally:
        conn.close()

    if include_runtime_caches:
        (ws / "campus_cache.json").write_text(json.dumps({"tasks": []}), encoding="utf-8")
        (ws / "gaming_cache.json").write_text(json.dumps({"deals": []}), encoding="utf-8")
        (ws / "github_trending_cache.json").write_text(json.dumps({"repos": []}), encoding="utf-8")

    return ws


def _unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_health_and_pulse_handle_missing_runtime_caches(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path, include_runtime_caches=False)
    app = create_app(
        workspace_dir=ws,
        live_mode=False,
        pocketdock_url=f"http://127.0.0.1:{_unused_local_port()}",
        pocketdock_key="",
        api_token="",
    )
    client = TestClient(app)

    health_res = client.get("/api/health")
    assert health_res.status_code == 200
    health = health_res.json()
    assert health["ok"] is True
    assert health["mode"] == "snapshot"
    assert health["db_ok"] is True
    assert health["pocketdock_reachable"] is False
    assert health["auth_required"] is False

    pulse_res = client.get("/api/pulse")
    assert pulse_res.status_code == 200
    pulse = pulse_res.json()
    assert pulse["mood"]["mood_key"] == "focused"
    assert pulse["protocol"]["mode"] == "normal"
    assert pulse["profile"]["user"]["name"] == "Bleu"
    assert pulse["campus"] is None
    assert pulse["gaming"] is None
    assert pulse["github"] is None
    assert len(pulse["journey"]) == 1


def test_memory_graph_fts5_sanitizes_punctuation(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    res = client.get("/api/memory/graph", params={"q": "Dota-2:7.42"})
    assert res.status_code == 200
    body = res.json()
    assert 1 in body["matched_rule_ids"]
    assert len(body["rules"]) == 3
    assert len(body["edges"]) == 3
    assert len(body["skills"]) == 1
    assert len(body["dreams"]) >= 1

    # Also ensure pure punctuation does not throw an FTS5 syntax error
    punct_res = client.get("/api/memory/graph", params={"q": "---:::***"})
    assert punct_res.status_code == 200
    assert punct_res.json()["matched_rule_ids"] == []


def test_snapshot_mutations_do_not_modify_disk(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    db_path = ws / "memory" / "hermes_memory.db"
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    forget_res = client.post("/api/memory/forget", json={"query": "Dota-2"})
    assert forget_res.status_code == 200
    assert forget_res.json() == {"ok": True, "removed": 1}

    link_res = client.post(
        "/api/memory/link",
        json={
            "cause": "deep_work_window",
            "relation": "accelerates",
            "effect": "friday_release",
            "confidence": 0.92,
        },
    )
    assert link_res.status_code == 200
    link_body = link_res.json()
    assert link_body["ok"] is True
    assert link_body["edge"]["cause"] == "deep_work_window"
    assert link_body["edge"]["effect"] == "friday_release"

    proto_res = client.post("/api/protocol", json={"mode": "workshop", "hours": 2})
    assert proto_res.status_code == 200
    assert proto_res.json()["protocol"]["mode"] == "workshop"

    # Session view reflects ephemeral overlay
    graph_after = client.get("/api/memory/graph").json()
    assert len(graph_after["rules"]) == 2
    assert any(
        e["cause"] == "deep_work_window" and e["effect"] == "friday_release"
        for e in graph_after["edges"]
    )

    # Disk SQLite & protocol file remain completely untouched
    conn = sqlite3.connect(db_path)
    try:
        rule_count = conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0]
        edge_count = conn.execute("SELECT COUNT(*) FROM causal_edges").fetchone()[0]
    finally:
        conn.close()
    assert rule_count == 3
    assert edge_count == 3
    assert not (ws / "friday_protocol.json").exists()


def test_node_action_rejects_unallowlisted_process(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    bad_kill = client.post(
        "/api/nodes/DESKTOP-8M96RAT/action",
        json={"action": "pc_kill", "target": "explorer; rm -rf"},
    )
    assert bad_kill.status_code in (400, 422)

    bad_action = client.post(
        "/api/nodes/vps/action",
        json={"action": "pc_kill", "target": "steam"},
    )
    assert bad_action.status_code in (400, 422)

    good_kill = client.post(
        "/api/nodes/DESKTOP-8M96RAT/action",
        json={"action": "pc_kill", "target": "steam"},
    )
    assert good_kill.status_code == 200


def test_auth_token_required_when_configured(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False, api_token="secret123")
    client = TestClient(app)

    assert client.get("/api/health").json()["auth_required"] is True

    unauth = client.post("/api/protocol", json={"mode": "workshop"})
    assert unauth.status_code == 401

    wrong = client.post(
        "/api/protocol",
        json={"mode": "workshop"},
        headers={"Authorization": "Bearer wrong"},
    )
    assert wrong.status_code == 401

    authed = client.post(
        "/api/protocol",
        json={"mode": "workshop"},
        headers={"Authorization": "Bearer secret123"},
    )
    assert authed.status_code == 200
    assert authed.json()["protocol"]["mode"] == "workshop"


def test_auth_non_ascii_header_returns_401_not_500(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False, api_token="secret123")
    client = TestClient(app)

    non_ascii_utf8 = client.post(
        "/api/protocol",
        json={"mode": "workshop"},
        headers=[(b"authorization", "Bearer café".encode("utf-8"))],
    )
    assert non_ascii_utf8.status_code == 401

    non_ascii_latin1 = client.post(
        "/api/protocol",
        json={"mode": "workshop"},
        headers=[(b"authorization", "Bearer café".encode("latin-1"))],
    )
    assert non_ascii_latin1.status_code == 401


def test_protocol_hours_validation_returns_422(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    for bad_hours in (0, -1, 8761, 1e12):
        res = client.post("/api/protocol", json={"mode": "workshop", "hours": bad_hours})
        assert res.status_code == 422, f"Expected 422 for hours={bad_hours}, got {res.status_code}"

    for raw_payload in (
        '{"mode": "workshop", "hours": NaN}',
        '{"mode": "workshop", "hours": Infinity}',
        '{"mode": "workshop", "hours": "NaN"}',
    ):
        res = client.post(
            "/api/protocol",
            content=raw_payload,
            headers={"Content-Type": "application/json"},
        )
        assert res.status_code == 422, f"Expected 422 for payload={raw_payload}, got {res.status_code}"


def test_pocketdock_malformed_task_ints_return_422(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(
        workspace_dir=ws,
        live_mode=False,
        pocketdock_url=f"http://127.0.0.1:{_unused_local_port()}",
    )
    client = TestClient(app)

    bad_tasks = [
        {"id": "t1", "title": "Bad priority", "priorityWeight": "high"},
        {"id": "t2", "title": "Bad createdAt", "createdAt": "not-a-timestamp"},
        {"id": "t3", "title": "Bad updatedAt", "updatedAt": None},
        {"id": "t4", "title": "Bad dueAt", "dueAt": "tomorrow"},
        {"id": "t5", "title": "Bad completedAt", "completedAt": True},
    ]
    for bad_task in bad_tasks:
        res = client.post("/api/pocketdock/push", json={"tasks": [bad_task]})
        assert res.status_code == 422, f"Expected 422 for {bad_task}, got {res.status_code}"


def test_live_cli_non_zero_exit_codes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import cli_runner
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=True)
    client = TestClient(app)

    async def fail_cli(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
        return 1, "", f"failed: {' '.join(args)}"

    monkeypatch.setattr(cli_runner, "run_cli_exec", fail_cli)

    proto_res = client.post("/api/protocol", json={"mode": "workshop"})
    assert proto_res.status_code == 502

    node_res = client.post(
        "/api/nodes/fedora/action",
        json={"action": "kulon_sync"},
    )
    assert node_res.status_code == 200
    node_body = node_res.json()
    assert node_body["ok"] is False
    assert node_body["output"]["returncode"] == 1

    link_res = client.post(
        "/api/memory/link",
        json={
            "cause": "disk_full",
            "relation": "breaks",
            "effect": "sync",
            "confidence": 0.9,
        },
    )
    assert link_res.status_code == 502


def test_sim_and_council_sse_streams(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    sim_res = client.post("/api/sim", json={"scenario": "rain_cikarang morning_commute"})
    assert sim_res.status_code == 200
    assert sim_res.headers["content-type"].startswith("text/event-stream")
    sim_events = _parse_sse(sim_res.text)
    assert [name for name, _ in sim_events] == ["telemetry", "cascade", "response"]
    telemetry_payload = sim_events[0][1]
    cascade_payload = sim_events[1][1]
    response_payload = sim_events[2][1]
    assert telemetry_payload["scenario"] == "rain_cikarang morning_commute"
    assert telemetry_payload["matched_count"] >= 1
    assert len(cascade_payload["chains"]) >= 1
    assert response_payload["preview"] is True
    assert isinstance(response_payload["friday_response"], str) and response_payload["friday_response"]

    council_res = client.post(
        "/api/council",
        json={
            "topic": "Should we prioritize nexus launch today?",
            "include_campus": True,
            "include_graph": True,
            "include_health": True,
        },
    )
    assert council_res.status_code == 200
    assert council_res.headers["content-type"].startswith("text/event-stream")
    council_events = _parse_sse(council_res.text)
    assert [name for name, _ in council_events] == [
        "models",
        "architect",
        "red_team",
        "verdict",
    ]
    assert len(council_events[0][1]["models"]) >= 1
    for _, payload in council_events[1:]:
        assert payload["preview"] is True
        assert isinstance(payload["response"], str) and payload["response"]


def test_pocketdock_offline_graceful_fallback(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(
        workspace_dir=ws,
        live_mode=False,
        pocketdock_url=f"http://127.0.0.1:{_unused_local_port()}",
        pocketdock_key="test-key",
    )
    client = TestClient(app)

    get_res = client.get("/api/pocketdock/tasks")
    assert get_res.status_code == 200
    assert get_res.json() == {"ok": True, "reachable": False, "tasks": []}

    new_task = {
        "id": "task-1",
        "title": "Verify Tailscale bridge",
        "notes": "From council verdict",
        "statusName": "TODO",
        "priorityWeight": 2,
        "dueAt": None,
        "serializedTags": "[\"nexus\"]",
        "sourcePocketItemId": None,
        "createdAt": 1732680000000,
        "updatedAt": 1732680000000,
        "completedAt": None,
    }
    push_res = client.post("/api/pocketdock/push", json={"tasks": [new_task]})
    assert push_res.status_code == 200
    push_body = push_res.json()
    assert push_body["ok"] is True
    assert push_body["reachable"] is False
    assert push_body["applied"] == 1
    assert len(push_body["tasks"]) == 1
    assert push_body["tasks"][0]["title"] == "Verify Tailscale bridge"

    get_after = client.get("/api/pocketdock/tasks")
    assert get_after.status_code == 200
    assert len(get_after.json()["tasks"]) == 1


def test_ephemeral_tasks_sort_newer_ahead_of_older_at_same_priority(tmp_path: Path) -> None:
    from friday_api import create_app

    ws = _seed_workspace(tmp_path)
    app = create_app(
        workspace_dir=ws,
        live_mode=False,
        pocketdock_url=f"http://127.0.0.1:{_unused_local_port()}",
    )
    client = TestClient(app)

    tasks = [
        {
            "id": "older-p2",
            "title": "Older priority 2",
            "priorityWeight": 2,
            "createdAt": 1732680001000,
            "updatedAt": 1732680001000,
        },
        {
            "id": "newer-p2",
            "title": "Newer priority 2",
            "priorityWeight": 2,
            "createdAt": 1732680005000,
            "updatedAt": 1732680005000,
        },
        {
            "id": "high-p5",
            "title": "Highest priority 5",
            "priorityWeight": 5,
            "createdAt": 1732680000000,
            "updatedAt": 1732680000000,
        },
    ]
    push_res = client.post("/api/pocketdock/push", json={"tasks": tasks})
    assert push_res.status_code == 200
    ordered_ids = [t["id"] for t in push_res.json()["tasks"]]
    assert ordered_ids == ["high-p5", "newer-p2", "older-p2"]


def test_run_doctor_heal_executes_once_on_non_json_or_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import cli_runner

    calls: list[list[str]] = []

    async def fake_non_json(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
        calls.append(args)
        return 0, "not valid json", ""

    monkeypatch.setattr(cli_runner, "run_cli_exec", fake_non_json)
    res_non_json = asyncio.run(cli_runner.run_doctor_heal())
    assert len(calls) == 1
    assert res_non_json == {"returncode": 0, "stdout": "not valid json", "stderr": ""}

    calls.clear()

    async def fake_error(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
        calls.append(args)
        return 1, '{"partial": true}', "heal failed"

    monkeypatch.setattr(cli_runner, "run_cli_exec", fake_error)
    res_error = asyncio.run(cli_runner.run_doctor_heal())
    assert len(calls) == 1
    assert res_error == {"returncode": 1, "stdout": '{"partial": true}', "stderr": "heal failed"}


def test_chat_status_and_stream_local_brain_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from friday_api import create_app

    monkeypatch.setenv("FRIDAY_DISABLE_OPENCLAW_CHAT", "1")
    ws = _seed_workspace(tmp_path)
    (ws / "brain").mkdir(parents=True, exist_ok=True)
    (ws / "brain" / "SOUL.md").write_text("Bleu is Maker & Master.", encoding="utf-8")
    (ws / "brain" / "IDENTITY.md").write_text("Name: Friday", encoding="utf-8")

    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    status_res = client.get("/api/chat/status")
    assert status_res.status_code == 200
    status_body = status_res.json()
    assert status_body["ok"] is True
    assert status_body["engines"]["local_brain"]["available"] is True
    assert "soul" in status_body["persona"]["loaded_files"]

    # Casual greeting must get a natural human reply, NOT a raw SQL/causal table dump
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={"messages": [{"role": "user", "content": "hows it going"}]},
    ) as greet_resp:
        assert greet_resp.status_code == 200
        greet_raw = "".join(greet_resp.iter_text())
    assert "| Cause |" not in greet_raw
    assert "Doing sharp, Bleu" in greet_raw

    # Stream an HTML preview request -> returns meta, delta, done with ```html block
    with client.stream(
        "POST",
        "/api/chat/stream",
        json={
            "messages": [{"role": "user", "content": "Build an interactive HTML preview card"}],
            "include_memory": True,
            "include_pulse": True,
            "include_graph": True,
        },
    ) as resp:
        assert resp.status_code == 200
        raw_text = "".join(resp.iter_text())

    assert "event: meta" in raw_text
    assert "event: delta" in raw_text
    assert "event: done" in raw_text
    assert "```html" in raw_text
