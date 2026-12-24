"""Unit tests for DesktopContextHub privacy allowlist and relevance-gated context."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from desktop_context import DesktopContextHub  # noqa: E402


def test_strips_raw_clipboard_and_allows_sanitized_metadata():
    hub = DesktopContextHub()
    hub.update_context(
        {
            "deviceId": "BLEU-PC",
            "capabilities": ["device.telemetry", "quick_capture"],
            "modules": {
                "clipboardMeta": {
                    "enabled": True,
                    "count": 4,
                    "latestKind": "code",
                    "rawText": "sk-SUPER_SECRET_SHOULD_BE_STRIPPED",
                },
                "activity": {
                    "currentApp": "Visual Studio Code",
                    "activeMode": "focus",
                    "category": "development",
                    "sessionSec": 1800,
                },
                "game": {
                    "active": True,
                    "name": "VALORANT",
                    "fps": 999,  # must never be trusted/fabricated
                    "gpuTempC": 68,
                    "vramUsedMb": 3800,
                },
                "pendingCapturesCount": 2,
                "confirmedProject": "AOI",
            },
        }
    )

    snap = hub.get_snapshot()
    assert snap["connected"] is True
    assert "rawText" not in snap["modules"]["clipboardMeta"]
    assert snap["modules"]["game"]["fps"] is None

    # Irrelevant query gets minimal Tier 1 presence only
    weather_ctx = hub.build_tiered_prompt_context("What is the weather tomorrow?")
    assert "VALORANT" not in weather_ctx
    assert "Visual Studio Code" not in weather_ctx
    assert "pending offline" not in weather_ctx

    # Relevant queries pull only matching context
    doing_ctx = hub.build_tiered_prompt_context("What am I working on right now?")
    assert "Visual Studio Code" in doing_ctx
    assert "30m" in doing_ctx
    assert "AOI" in doing_ctx

    game_ctx = hub.build_tiered_prompt_context("What game am I playing and how are temps?")
    assert "VALORANT" in game_ctx
    assert "FPS unavailable" in game_ctx
    assert "999" not in game_ctx

    sync_ctx = hub.build_tiered_prompt_context("Any pending capture sync?")
    assert "2" in sync_ctx


def test_water_lww_allows_legitimate_decrease_and_rejects_stale_overwrite():
    hub = DesktopContextHub()
    t1 = 2_000_000_000_000
    w1 = hub.update_water(intake_ml=1000, goal_ml=2400, client_updated_at=t1, source="desktop")
    assert w1["intakeMl"] == 1000
    assert w1["version"] == 1
    assert w1["staleRejected"] is False

    # Delayed stale payload (t1 - 5000) MUST NOT overwrite newer state
    stale = hub.update_water(intake_ml=250, client_updated_at=t1 - 5000, source="web")
    assert stale["staleRejected"] is True
    assert hub.get_water()["intakeMl"] == 1000

    # Legitimate undo/reset with newer timestamp MUST succeed even though value decreased
    w2 = hub.update_water(intake_ml=500, client_updated_at=t1 + 5000, source="desktop")
    assert w2["staleRejected"] is False
    assert w2["intakeMl"] == 500
    assert w2["version"] == 2

    # Heartbeat with stale water timestamp must NOT regress water
    hub.update_context({"deviceId": "PC", "modules": {"water": {"intakeMl": 100, "goalMl": 2400, "updatedAt": t1}}})
    assert hub.get_water()["intakeMl"] == 500


def test_sanitizes_other_monitors_prayer_and_preferences_lww():
    hub = DesktopContextHub()
    hub.update_context(
        {
            "deviceId": "PC",
            "modules": {
                "activity": {
                    "currentApp": "chrome.exe",
                    "activeMode": "focus",
                    "category": "research",
                    "sessionSec": 120,
                    "visibleOtherMonitors": [
                        {"displayName": "Code.exe", "monitorLabel": "Monitor 2", "windowTitle": "SECRET_TITLE"}
                    ],
                },
                "prayer": {
                    "city": "Bekasi",
                    "phase": "sunset",
                    "phaseLabel": "Sunset",
                    "nextPrayer": "Maghrib",
                    "nextTime": "18:04",
                    "countdown": "0h 19m",
                    "shiftMin": 0,
                    "isNight": False,
                },
            },
        }
    )
    snap = hub.get_snapshot()
    assert snap["syncStatus"] == "live"
    assert snap["modules"]["activity"]["currentApp"] == "chrome"
    other = snap["modules"]["activity"]["visibleOtherMonitors"][0]
    assert other == {"displayName": "Code", "monitorLabel": "Monitor 2"}
    assert "windowTitle" not in other
    assert snap["modules"]["prayer"]["nextPrayer"] == "Maghrib"

    t = 2_000_000_000_000
    p1 = hub.update_preferences({"waterGoalMl": 2800, "prayerCity": "Jakarta", "updatedAt": t}, source="web")
    assert p1["waterGoalMl"] == 2800
    assert p1["prayerCity"] == "Jakarta"
    assert p1["version"] == 1
    p_stale = hub.update_preferences({"waterGoalMl": 1800, "updatedAt": t - 100}, source="desktop")
    assert p_stale["staleRejected"] is True
    assert hub.get_preferences()["waterGoalMl"] == 2800


def test_rate_limiter_and_nonce_replay_guard():
    hub = DesktopContextHub()
    for _ in range(3):
        assert hub.allow_rate("test_bucket", limit=3, window_sec=60.0) is True
    assert hub.allow_rate("test_bucket", limit=3, window_sec=60.0) is False

    # Same nonce rejected on second attempt (no pending cmd, records nonce)
    assert hub.resolve_command_result("unknown", {"nonce": "abc123"}) is False
    assert "abc123" in hub._seen_nonces
