"""Tests for AOI Control Center: real pause/resume, active-hours schedule windows, token caps & API."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from control_center import ControlCenterEngine
from friday_api import create_app

WIB = timezone(timedelta(hours=7))


def test_control_center_schedule_windows_and_token_cap(tmp_path: Path) -> None:
    cc = ControlCenterEngine(tmp_path / "ws", auto_init=True)

    # Normal daytime window 07:00 - 23:00 WIB
    cc.update_feature(
        "intel_crawler",
        {
            "enabled": True,
            "schedule_enabled": True,
            "active_start_wib": "07:00",
            "active_end_wib": "23:00",
            "daily_token_cap": 5000,
        },
    )
    ok_day, _ = cc.should_run_now("intel_crawler", now_wib=datetime(2026, 12, 11, 10, 0, tzinfo=WIB))
    assert ok_day is True
    ok_night, reason_night = cc.should_run_now("intel_crawler", now_wib=datetime(2026, 12, 11, 2, 0, tzinfo=WIB))
    assert ok_night is False
    assert "outside_schedule" in reason_night

    # Overnight window 22:00 - 06:00 WIB
    cc.update_feature(
        "learning_dream",
        {"enabled": True, "schedule_enabled": True, "active_start_wib": "22:00", "active_end_wib": "06:00"},
    )
    ok_late, _ = cc.should_run_now("learning_dream", now_wib=datetime(2026, 12, 11, 23, 30, tzinfo=WIB))
    ok_early, _ = cc.should_run_now("learning_dream", now_wib=datetime(2026, 12, 11, 3, 0, tzinfo=WIB))
    ok_noon, _ = cc.should_run_now("learning_dream", now_wib=datetime(2026, 12, 11, 12, 0, tzinfo=WIB))
    assert ok_late is True and ok_early is True and ok_noon is False

    # Daily token cap safeguard
    ok_cap, reason_cap = cc.should_run_now(
        "intel_crawler",
        today_tokens_by_source={"intel": 5200},
        now_wib=datetime(2026, 12, 11, 10, 0, tzinfo=WIB),
    )
    assert ok_cap is False
    assert "daily_token_cap_reached" in reason_cap


def test_control_center_api_pause_resume_and_real_side_effects(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_BROWSER_ENABLED", "1")
    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False, api_token="op-tok")
    client = TestClient(app)
    headers = {"Authorization": "Bearer op-tok"}

    ov = client.get("/api/control/overview?days=7", headers=headers)
    assert ov.status_code == 200
    body = ov.json()
    assert len(body["features"]) >= 9
    assert len(body["timeline"]) == 7

    # Pause web_browser -> actually sets AOI_BROWSER_ENABLED=0
    p = client.patch("/api/control/features/web_browser", json={"enabled": False}, headers=headers)
    assert p.status_code == 200
    assert p.json()["feature"]["live_state"] == "paused"
    assert os.environ.get("AOI_BROWSER_ENABLED") == "0"

    # Resume web_browser -> restores AOI_BROWSER_ENABLED=1
    r = client.patch("/api/control/features/web_browser", json={"enabled": True}, headers=headers)
    assert r.status_code == 200
    assert r.json()["feature"]["live_state"] == "active"
    assert os.environ.get("AOI_BROWSER_ENABLED") == "1"

    # Trigger real on-demand run for beam_telegram_sync
    run_res = client.post("/api/control/features/beam_telegram_sync/run", headers=headers)
    assert run_res.status_code == 200
    assert run_res.json()["feature"]["total_runs"] == 1

    # Global freeze-all & resume-all
    fz = client.post("/api/control/freeze-all", headers=headers)
    assert fz.status_code == 200
    assert "intel_crawler" in fz.json()["affected"]
    rs = client.post("/api/control/resume-all", headers=headers)
    assert rs.status_code == 200
