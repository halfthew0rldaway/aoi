"""Integration tests for real-time desktop observation grounding, voice takeover,
OCR fallback, FastAPI desktop routes, and Notch/Web shared computer-use state.
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from api.routes_conversation import build_router
from capability_registry import CAPABILITY_REGISTRY
from conversation_coordinator import ConversationCoordinator
from hybrid_computer_use import (
    FrameObservation,
    ground_control_hybrid,
)


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db = tmp_path / "realtime_cu.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_frame_payload_grounding_uia_ocr_password_and_ambiguity() -> None:
    obs = FrameObservation.from_desktop_frame_payload(
        {
            "frameId": 14,
            "targetKind": "monitor",
            "targetId": "display-2",
            "srcX": 1920,
            "srcY": -150,
            "srcW": 1080,
            "srcH": 1920,
            "width": 608,
            "height": 1080,
            "scaleFactor": 1.0,
            "changeRatio": 0.08,
            "cursorX": 2400,
            "cursorY": 500,
        },
        monitor_id="mon-2",
        rect_fingerprint="77:1920,-150,1080x1920",
    )
    assert obs.frame_id == 14 and obs.src_y == -150 and obs.monitor_id == "mon-2"

    # UIA takes precedence over OCR and skips password fields
    uia = [
        {"name": "Search", "automationId": "password-box", "isPassword": True, "bounds": [10, 10, 50, 20]},
        {"name": "Search", "automationId": "search-input", "isPassword": False, "bounds": [2000, 100, 200, 40]},
    ]
    ocr = [{"text": "Search", "confidence": 0.91, "norm_center": [0.5, 0.5]}]
    hit_uia = ground_control_hybrid("Search", obs=obs, uia_elements=uia, ocr_boxes=ocr)
    assert hit_uia.ok is True and hit_uia.source == "uia"
    assert hit_uia.physical_x == 2100 and hit_uia.physical_y == 120

    # Password-only UIA element is redacted (falls back safely to OCR or not found)
    hit_pwd = ground_control_hybrid(
        "Password",
        obs=obs,
        uia_elements=[{"name": "Password", "isPassword": True, "bounds": [10, 10, 100, 30]}],
    )
    assert hit_pwd.ok is False and hit_pwd.source == "none"

    # Missing UIA falls back to local OCR mapped onto negative-Y portrait desktop coords!
    hit_ocr = ground_control_hybrid("Play", obs=obs, uia_elements=[], ocr_boxes=[{"text": "Play", "confidence": 0.88, "norm_center": [0.5, 0.5]}])
    assert hit_ocr.ok is True and hit_ocr.source == "local_ocr"
    assert hit_ocr.physical_x is not None and 2458 <= hit_ocr.physical_x <= 2461
    assert hit_ocr.physical_y is not None and 808 <= hit_ocr.physical_y <= 811

    # Ambiguous OCR matches refused honestly
    hit_amb = ground_control_hybrid(
        "Red",
        obs=obs,
        ocr_boxes=[
            {"text": "Red", "confidence": 0.9, "norm_center": [0.2, 0.3]},
            {"text": "Red", "confidence": 0.85, "norm_center": [0.2, 0.5]},
        ],
    )
    assert hit_amb.ok is False and hit_amb.ambiguous is True and hit_amb.reason == "ambiguous_ocr_matches"


def test_desktop_routes_voice_takeover_and_shared_snapshot(tmp_path: Path) -> None:
    coord = _make_coord(tmp_path)
    app = FastAPI()
    app.include_router(build_router(SimpleNamespace(conversation_coordinator=coord)))
    client = TestClient(app)

    cid = "conv-cu-rt"
    st = coord.get_or_create_state(cid)
    st.origin_device_id = "DESKTOP-BLEU"

    # 1. Post real frame metadata from DesktopVisionService
    r_obs = client.post(
        f"/api/conversation/{cid}/desktop/observation",
        json={
            "frame_id": 21,
            "target_kind": "window",
            "target_id": "Spotify",
            "monitor_id": "mon-2",
            "src_x": 1920,
            "src_y": -150,
            "src_w": 1080,
            "src_h": 1920,
            "width": 608,
            "height": 1080,
            "scale_factor": 1.0,
            "rect_fingerprint": "101:1920,-150,1080x1920",
            "change_ratio": 0.11,
            "cursor_x": 2200,
            "cursor_y": 300,
            "mode": "direct_control",
        },
    )
    assert r_obs.status_code == 200
    cu = r_obs.json()["computer_use"]
    assert cu["mode"] == "direct_control"
    assert cu["observation_fresh"] is True
    assert cu["latest_observation"]["frame_id"] == 21
    assert cu["system2_configured"] is False

    # 2. Active snapshot shared between Notch and Web exposes identical computer_use state
    snap = coord.get_active_snapshot(cid)
    assert snap["computer_use"]["latest_observation"]["frame_id"] == 21
    assert snap["computer_use"]["mode"] == "direct_control"

    # 3. Acquire input lease, then voice interrupt (cancel_task=False) MUST release input lease!
    ok, _, _ = coord.input_ownership.acquire(device_id="DESKTOP-BLEU", task_id="tsk-typing")
    assert ok is True
    assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is True
    coord.notify_interrupt(cid, client_id="notch-1", reason="user_spoke", cancel_task=False)
    assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is False
    st_res = client.get(f"/api/conversation/{cid}/desktop/status")
    assert st_res.status_code == 200
    assert "voice_interrupt" in st_res.json()["computer_use"]["last_takeover_reason"]

    # 4. Explicit takeover endpoint also releases lease immediately
    coord.input_ownership.acquire(device_id="DESKTOP-BLEU", task_id="tsk-clicking")
    r_tk = client.post(f"/api/conversation/{cid}/desktop/takeover", json={"device_id": "DESKTOP-BLEU", "reason": "manual_override"})
    assert r_tk.status_code == 200 and r_tk.json()["released"] is True
    assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is False


def test_capture_and_input_capabilities_registered() -> None:
    ids = {c["capability_id"] for c in CAPABILITY_REGISTRY.list_capabilities()}
    assert "local.desktop.capture_frame" in ids
    assert "local.desktop.dispatch_input" in ids
