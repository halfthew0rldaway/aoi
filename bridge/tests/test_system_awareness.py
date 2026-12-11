"""Tests for AOI / Friday Operational Self-Awareness & Continuous System Intelligence."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from friday_api import create_app
from system_awareness import SystemAwarenessEngine
from tools.workspace_ops import handle_inspect_system_awareness


def test_system_awareness_reconcile_dedup_diff_and_zero_secret_leak(
    tmp_path: Path, monkeypatch
) -> None:
    secret_val = "ULTRA_SECRET_DO_NOT_LEAK_991122"
    monkeypatch.setenv("FRIDAY_API_TOKEN", secret_val)
    monkeypatch.setenv("GEMINI_API_KEY", secret_val)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", secret_val)

    engine = SystemAwarenessEngine(tmp_path / "memory" / "system_awareness.db", workspace_dir=tmp_path)

    # 1. Initial reconcile
    r1 = engine.reconcile(trigger="test_startup")
    assert r1["ok"] is True
    assert r1["changes_detected"] >= 1
    manifest = r1["manifest"]
    assert manifest["infrastructure"]["cpu"]["allocated_vcpus"]["value"] >= 1
    assert manifest["infrastructure"]["memory"]["allocated_ram_gb"]["value"] > 0
    assert len(manifest["capabilities"]) >= 10
    assert len(manifest["architecture_relationships"]) >= 5

    # Zero secret leak check
    serialized = json.dumps(engine.get_overview())
    assert secret_val not in serialized

    # 2. Re-running reconcile with no changes produces 0 duplicate changelog rows
    r2 = engine.reconcile(trigger="test_repeat")
    assert r2["ok"] is True
    assert r2["changes_detected"] == 0

    # 3. Simulated failure preserves last known valid manifest & raises stale_warning
    monkeypatch.setattr(engine, "collect_infrastructure_manifest", lambda: (_ for _ in ()).throw(RuntimeError("probe_boom")))
    r3 = engine.reconcile(trigger="test_failure")
    assert r3["ok"] is False
    assert r3["preserved_last_valid_manifest"] is True
    assert engine.get_current_manifest() is not None
    health = engine.get_awareness_health()
    assert health["stale_warning"] is True
    assert "probe_boom" in health["stale_reason"]


def test_inspect_system_awareness_tool_and_api_routes(tmp_path: Path) -> None:
    engine = SystemAwarenessEngine(tmp_path / "memory" / "system_awareness.db", workspace_dir=tmp_path)
    out = json.loads(
        asyncio.run(
            handle_inspect_system_awareness(
                {"section": "overview", "refresh": True},
                system_awareness=engine,
            )
        )
    )
    assert out["ok"] is True
    assert out["registered_tools_count"] >= 10
    assert isinstance(out["capabilities_summary"], list)

    # API routes contract
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    ov = client.get("/api/awareness/overview", headers=headers)
    assert ov.status_code == 200
    assert ov.json()["ok"] is True

    ref = client.post("/api/awareness/refresh", headers=headers)
    assert ref.status_code == 200
    assert ref.json()["ok"] is True

    chg = client.get("/api/awareness/changelog?limit=10", headers=headers)
    assert chg.status_code == 200
    assert chg.json()["ok"] is True
    assert chg.json()["count"] >= 1
