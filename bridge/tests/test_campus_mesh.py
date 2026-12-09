from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

import compute_mesh
from campus_engine import WIB, campus_preparation_candidates, find_campus_activity
from compute_mesh import CAMPUS_JOB, ComputeMeshStore
from snapshot_store import SnapshotStore


WINDOWS = "campus-windows"
FEDORA = "campus-fedora"
URL = "https://kuliahonline.undira.ac.id/mod/assign/view.php?id=42"


def ready(mesh, worker_id, platform):
    token = mesh.set_campus_credential(worker_id)
    with mesh.campus_worker(worker_id, token):
        mesh.register_worker({"worker_id": worker_id, "platform": platform, "capabilities": [CAMPUS_JOB]})
        mesh.heartbeat_worker(worker_id, telemetry={"campus_auth": "credentials_ready"})
    mesh.authorize_worker(worker_id, scope="15m")
    return token


def complete(mesh, job, worker_id, snapshot):
    return mesh.complete_job(job["job_id"], worker_id, ok=True, lease_token=job["lease_token"],
                             result={"snapshot": snapshot}, campus_only=True)


def test_disconnected_worker_recovers_on_second_device_and_publishes_once(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(compute_mesh.time, "time", lambda: clock[0])
    mesh = ComputeMeshStore(tmp_path)
    job = mesh.enqueue_job(job_type=CAMPUS_JOB, payload={})["job"]
    assert mesh.enqueue_job(job_type=CAMPUS_JOB, payload={})["deduped"]
    assert mesh.claim_next_job(WINDOWS) is None
    ready(mesh, WINDOWS, "win32")
    first = mesh.claim_next_job(WINDOWS, lease_seconds=45)
    assert first["job_id"] == job["job_id"]

    # Restart the coordinator and move past the worker's last job lease.
    clock[0] += 46
    mesh = ComputeMeshStore(tmp_path)
    ready(mesh, FEDORA, "linux")
    second = mesh.claim_next_job(FEDORA)
    assert second["job_id"] == first["job_id"]
    assert second["lease_token"] != first["lease_token"]
    snapshot = {"user": {"nim": "synthetic"}, "courses": [
        {"id": 1, "subject": "Fixture course", "assignments": [{"id": 42, "title": "Fixture assignment", "url": URL}]}
    ]}
    with pytest.raises(ValueError, match="Stale lease"):
        complete(mesh, first, WINDOWS, snapshot)
    assert not complete(mesh, second, FEDORA, snapshot)["already_completed"]
    assert complete(mesh, second, FEDORA, {"courses": []})["already_completed"]
    stored = SnapshotStore(tmp_path, campus_mesh=mesh).get_campus()
    assert stored["source_worker_id"] == FEDORA
    assert "user" not in stored
    assert find_campus_activity(stored, URL)["title"] == "Fixture assignment"
    assert find_campus_activity(stored, "https://kuliahonline.undira.ac.id.example/mod/assign/view.php?id=42") is None


def test_both_online_claim_once_cancel_and_rotate(tmp_path):
    mesh = ComputeMeshStore(tmp_path)
    windows_token = ready(mesh, WINDOWS, "win32")
    ready(mesh, FEDORA, "linux")
    mesh.enqueue_job(job_type=CAMPUS_JOB, payload={})
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(mesh.claim_next_job, WINDOWS)
        second = pool.submit(ComputeMeshStore(tmp_path).claim_next_job, FEDORA)
        claims = [job for job in (first.result(), second.result()) if job]
    assert len(claims) == 1
    claim = claims[0]
    assert mesh.cancel_campus_job()
    assert not mesh.renew_campus_job(claim["job_id"], claim["assigned_worker_id"], claim["lease_token"])
    with pytest.raises(ValueError, match="Stale lease"):
        complete(mesh, claim, claim["assigned_worker_id"], {"courses": []})
    new_token = mesh.set_campus_credential(WINDOWS)
    assert not mesh.verify_campus_credential(WINDOWS, windows_token)
    assert mesh.verify_campus_credential(WINDOWS, new_token)
    mesh.enqueue_job(job_type=CAMPUS_JOB, payload={"platform": "win32"})
    assert mesh.claim_next_job(FEDORA) is None
    assert mesh.claim_next_job(WINDOWS) is None


def test_legacy_completion_rejects_missing_token_or_revoked_lease(tmp_path):
    mesh = ComputeMeshStore(tmp_path)
    mesh.register_worker({"worker_id": "cpu", "capabilities": ["ocr_chunk"]})
    mesh.authorize_worker("cpu")
    mesh.enqueue_job(job_type="ocr_chunk", payload={})
    job = mesh.claim_next_job("cpu")
    with pytest.raises(ValueError, match="Stale lease"):
        mesh.complete_job(job["job_id"], "cpu", ok=True)
    mesh.revoke_worker("cpu")
    with pytest.raises(ValueError, match="Stale lease"):
        mesh.complete_job(job["job_id"], "cpu", ok=True, lease_token=job["lease_token"])


def test_preparation_requires_fresh_snapshot_and_skips_conflicting_dates():
    now = datetime(2026, 12, 9, 8, tzinfo=WIB)
    deadline = now + timedelta(hours=8)
    assignment = {"title": "Fixture assignment", "url": URL, "needs_action": True, "due_date_iso": deadline.isoformat()}
    assignments = [assignment, dict(assignment)]
    snapshot = {"courses": [{"subject": "Fixture course", "assignments": assignments}]}
    result = campus_preparation_candidates(snapshot, last_success=now.timestamp(), now=now)
    assert len(result) == 1 and result[0]["due_at"] == deadline.isoformat()
    assert campus_preparation_candidates(snapshot, last_success=now.timestamp() - 49 * 3600, now=now) == []
    assignments[1]["due_date_iso"] = (deadline + timedelta(hours=1)).isoformat()
    assert campus_preparation_candidates(snapshot, last_success=now.timestamp(), now=now) == []


def test_campus_routes_scope_device_credential_and_context(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    from fastapi.testclient import TestClient

    import friday_api

    headers = {"Authorization": "Bearer fixture-operator"}
    capture = {}

    async def stream(**kwargs):
        capture.update(kwargs)
        yield "meta", {"engine": "fixture"}
        yield "done", {"full_text": "Fixture answer"}

    monkeypatch.setattr(friday_api, "stream_friday_chat", stream)
    app = friday_api.create_app(workspace_dir=tmp_path, live_mode=False, api_token="fixture-operator")
    with TestClient(app) as client:
        base = f"/api/mesh/campus/devices/{WINDOWS}"
        assert client.post(base).status_code == 401
        token = client.post(base, headers=headers).json()["token"]
        device = {"X-AOI-Device-Token": token}
        assert client.post(base + "/register", headers=device, json={"platform": "win32"}).status_code == 200
        assert client.post(base + "/authorize", headers=device, json={}).status_code == 404
        assert client.post("/api/mesh/authorize", headers=device, json={"worker_id": WINDOWS}).status_code == 401
        assert client.post("/api/mesh/register", headers=headers, json={"worker_id": " " + WINDOWS}).status_code == 422
        assert client.post("/api/mesh/authorize", headers=headers, json={"worker_id": WINDOWS}).status_code == 200
        assert client.post("/api/mesh/campus/sync", headers=headers).status_code == 200
        assert client.post(base + "/claim", headers=device, json={}).json()["job"] is None
        client.post(base + "/heartbeat", headers=device, json={"campus_auth": "credentials_ready"})
        job = client.post(base + "/claim", headers=device, json={}).json()["job"]
        assert client.post(base + "/renew", headers=device, json=job).json()["active"]
        snapshot = {"courses": [{"subject": "Fixture course", "assignments": [
            {"title": "Fixture assignment", "url": URL, "description": "Fixture requirements"},
        ]}]}
        assert client.post(base + "/complete", headers=device, json={**job, "ok": True, "snapshot": snapshot}).status_code == 200
        assert client.get("/api/pulse").json()["campus"] is None
        assert client.get("/api/pulse", headers=headers).json()["campus"]["source_worker_id"] == WINDOWS
        body = {"messages": [{"role": "user", "content": "Explain this."}],
                "selected_context": {"kind": "kulon_activity", "source_id": URL}}
        assert client.post("/api/chat/stream", headers=device, json=body).status_code == 401
        res = client.post("/api/chat/stream", headers=headers, json=body)
        assert res.status_code == 200 and "event: reference" in res.text
        assert capture["selected_evidence"]["body"] == "Fixture requirements"
        assert capture["messages"] == body["messages"]
        body["selected_context"]["source_id"] = URL + "0"
        client.post("/api/chat/stream", headers=headers, json=body)
        assert capture["selected_evidence"]["availability"] == "source unavailable"
        assert "body" not in capture["selected_evidence"]


def test_context_fallback_keeps_the_resolved_reference(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    import asyncio

    import friday_chat

    async def ollama_unavailable():
        return False, []

    monkeypatch.setattr(friday_chat, "probe_ollama", ollama_unavailable)
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_: {"configured": False})
    monkeypatch.setenv("FRIDAY_DISABLE_OPENCLAW_CHAT", "1")

    async def run():
        async for event, payload in friday_chat.stream_friday_chat(
            SnapshotStore(tmp_path), [{"role": "user", "content": "Explain the selected source."}],
            include_memory=False, include_pulse=False, include_graph=False, include_tasks=False,
            selected_evidence={"kind": "note", "availability": "resolved", "body": "Fixture document",
                               "reference": {"id": "a" * 20, "title": "Fixture note"}},
        ):
            if event == "done":
                return payload

    result = asyncio.run(run())
    assert result["fallback"] is True
    assert "#aoi-ref-" + "a" * 20 in result["full_text"]
