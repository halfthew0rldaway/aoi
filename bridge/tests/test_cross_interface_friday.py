"""Tests for Unified Friday Identity, Shared Conversation Persistence & Privacy-Gated Desktop Context."""

from __future__ import annotations

from pathlib import Path

from desktop_context import DesktopContextHub
from ops_engine import OpsEngine


def test_canonical_thread_cross_interface_continuity_and_dedup(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path / "ops.db")

    # 1. Turn originates on AOI Web
    t1 = ops.append_chat_turn(
        "thr-shared-1",
        user_content="Research Rust Tauri performance",
        assistant_content="Tauri uses native WebView2 with low RAM overhead.",
        source_interface="aoi_web",
        turn_id="turn-1",
    )
    assert t1["id"] == "thr-shared-1"
    assert len(t1["messages"]) == 2
    assert t1["messages"][0]["sourceInterface"] == "aoi_web"

    # 2. Same conversation continues on Friday Notch (no fragmentation!)
    t2 = ops.append_chat_turn(
        "thr-shared-1",
        user_content="Continue that research on my desktop",
        assistant_content="Continuing our Tauri performance thread from Web.",
        source_interface="friday_notch",
        device_id="BLEU-PC",
        turn_id="turn-2",
    )
    assert len(t2["messages"]) == 4
    assert t2["messages"][2]["sourceInterface"] == "friday_notch"
    assert t2["messages"][2]["deviceId"] == "BLEU-PC"

    # 3. Duplicate replay of turn-2 must NOT duplicate messages
    t3 = ops.append_chat_turn(
        "thr-shared-1",
        user_content="Continue that research on my desktop",
        assistant_content="Continuing our Tauri performance thread from Web.",
        source_interface="friday_notch",
        device_id="BLEU-PC",
        turn_id="turn-2",
    )
    assert len(t3["messages"]) == 4

    fetched = ops.get_chat_thread("thr-shared-1")
    assert fetched is not None
    assert len(fetched["messages"]) == 4


def test_desktop_context_privacy_and_tiered_injection(tmp_path: Path) -> None:
    hub = DesktopContextHub(state_path=tmp_path / "desktop_context.json")

    # Disconnected by default — Friday must honestly report disconnected
    offline_ctx = hub.build_tiered_prompt_context("What song am I playing?")
    assert "DISCONNECTED" in offline_ctx
    assert "Desktop Media" not in offline_ctx

    # Publish snapshot (including accidental sensitive clipboard text that MUST be stripped)
    hub.update_context(
        {
            "deviceId": "BLEU-PC",
            "interfaceType": "friday_notch",
            "capabilities": ["local.launch_app", "media.session", "water.tracking"],
            "permissions": {"mediaSessions": True, "clipboardAccess": False},
            "modules": {
                "media": {"playing": True, "title": "Zaman", "artist": "Alkateri", "sourceApp": "Spotify"},
                "water": {"intakeMl": 1000, "goalMl": 2400},
                "clipboardMeta": {
                    "enabled": False,
                    "count": 3,
                    "latestKind": "text",
                    "rawSecret": "SUPER_SECRET_PASSWORD_123",
                },
            },
        }
    )

    snap = hub.get_snapshot()
    assert snap["connected"] is True
    assert "rawSecret" not in str(snap)

    # Tier 1 only on unrelated query (no media/water dump!)
    casual_ctx = hub.build_tiered_prompt_context("Hey Friday, tell me a joke")
    assert "CONNECTED" in casual_ctx
    assert "Zaman" not in casual_ctx
    assert "Canonical Hydration" not in casual_ctx

    # Tier 2 injects media only when asked about music
    music_ctx = hub.build_tiered_prompt_context("What song am I playing?")
    assert "Zaman" in music_ctx
    assert "Alkateri" in music_ctx

    # Canonical water update persists and reflects in prompt
    hub.update_water(add_ml=250)
    water_ctx = hub.build_tiered_prompt_context("How much water have I had today?")
    assert "1250 ml / 2400 ml" in water_ctx


def test_desktop_command_channel_end_to_end(tmp_path: Path) -> None:
    import asyncio

    async def _run() -> None:
        hub = DesktopContextHub(state_path=tmp_path / "desktop_cmd.json")

        # 1. Arbitrary shell action is strictly rejected
        rejected = await hub.dispatch_command("shell_exec", {"cmd": "rm -rf /"})
        assert rejected["ok"] is False
        assert rejected["status"] == "rejected"

        # 2. Disconnected desktop reports desktop_offline honestly
        offline = await hub.dispatch_command("launch_app", {"query": "Spotify"})
        assert offline["ok"] is False
        assert offline["status"] == "desktop_offline"

        # 3. Water action works canonically even when desktop is offline
        water_res = await hub.dispatch_command("water_add", {"addMl": 300})
        assert water_res["ok"] is True
        assert water_res["water"]["intakeMl"] == 300

        # 4. Connected desktop subscriber receives typed command and returns execution result
        sub_id, queue = hub.subscribe_commands()
        assert hub.get_snapshot()["commandChannelConnected"] is True

        async def _mock_desktop_worker() -> None:
            cmd = await queue.get()
            assert cmd["action"] == "launch_app"
            assert cmd["params"]["query"] == "Spotify"
            assert cmd["nonce"]
            assert cmd["expiresAtSec"] > cmd["issuedAtSec"]
            hub.resolve_command_result(
                cmd["cmdId"],
                {"ok": True, "status": "focused", "message": "Switched to Spotify", "totalMs": 3},
            )

        worker = asyncio.create_task(_mock_desktop_worker())
        res = await hub.dispatch_command("launch_app", {"query": "Spotify"}, timeout_sec=3.0)
        await worker
        hub.unsubscribe_commands(sub_id)

        assert res["ok"] is True
        assert res["status"] == "focused"
        assert res["provider"] == "friday_native_direct"
        assert isinstance(res["roundTripMs"], int)

    asyncio.run(_run())
