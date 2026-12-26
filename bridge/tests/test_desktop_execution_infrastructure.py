"""Tests for Unified Desktop Execution Infrastructure (UFO²-style native stack + Playwright)."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent.parent
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from browser_automation import _is_safe_http_url, probe_playwright_status
from capability_registry import CAPABILITY_REGISTRY
from conversation_coordinator import ConversationCoordinator
from desktop_execution import (
    COMPATIBILITY_MATRIX,
    DESKTOP_OPERATIONS,
    StageProfiler,
    get_optional_external_adapters_status,
    parse_window_or_monitor_command,
)


def test_parse_window_and_monitor_commands_deterministic() -> None:
    cmd = parse_window_or_monitor_command("Move Spotify to my second monitor")
    assert cmd is not None
    assert cmd.action == "move_to_monitor"
    assert cmd.target_app == "spotify"
    assert cmd.target_monitor == "second"

    snap = parse_window_or_monitor_command("Put Word on the left half of my main display")
    assert snap is not None
    assert snap.action == "snap"
    assert snap.target_app == "winword"
    assert snap.snap == "left_half"
    assert snap.target_monitor == "main"

    mx = parse_window_or_monitor_command("Maximize Chrome")
    assert mx is not None
    assert mx.action == "maximize"
    assert mx.target_app == "chrome"

    mons = parse_window_or_monitor_command("Show all displays")
    assert mons is not None
    assert mons.action == "list_monitors"

    whats = parse_window_or_monitor_command("What is open on display two?")
    assert whats is not None
    assert whats.action == "list_windows"
    assert whats.target_monitor == "display 2"

    this_win = parse_window_or_monitor_command("Move this window to the right monitor")
    assert this_win is not None
    assert this_win.target_app == "active"
    assert this_win.target_monitor == "right"

    show_right = parse_window_or_monitor_command("Show the right monitor.")
    assert show_right is not None
    assert show_right.action == "list_windows"
    assert show_right.target_monitor == "right"

    restore_prev = parse_window_or_monitor_command("Restore Spotify to its previous position.")
    assert restore_prev is not None
    assert restore_prev.action == "restore_previous"
    assert restore_prev.target_app == "spotify"

    # Cross-device isolation: Fedora utterances must NOT hit Windows window parser
    assert parse_window_or_monitor_command("Move Spotify to my Fedora laptop") is None


def test_stage_profiler_and_compatibility_matrix() -> None:
    prof = StageProfiler(task_id="tsk-1")
    prof.start("device_routing")
    prof.finish("device_routing", ok=True, detail="windows-desktop")
    prof.start("window_action")
    prof.finish("window_action", ok=True, detail="verified")
    s = prof.summary()
    assert s["task_id"] == "tsk-1"
    assert len(s["stages"]) == 2
    assert s["total_ms"] >= 0.0

    assert "ufo3_galaxy" in COMPATIBILITY_MATRIX
    assert "ufo2_windows" in COMPATIBILITY_MATRIX
    assert "omniparser_v2" in COMPATIBILITY_MATRIX
    assert "desktop.list_monitors" in DESKTOP_OPERATIONS
    assert "desktop.move_window" in DESKTOP_OPERATIONS

    status = get_optional_external_adapters_status()
    assert status["omniparser"]["enabled"] is False
    assert status["ufo2_mcp"]["enabled"] is False


def test_playwright_ssrf_guards_and_probe() -> None:
    assert _is_safe_http_url("https://example.com")[0] is True
    assert _is_safe_http_url("http://127.0.0.1:8080")[0] is False
    assert _is_safe_http_url("http://localhost:3000")[0] is False
    assert _is_safe_http_url("http://192.168.1.1")[0] is False
    assert _is_safe_http_url("http://2130706433/")[0] is False
    assert _is_safe_http_url("http://0x7f000001/")[0] is False
    assert _is_safe_http_url("http://0177.0.0.1/")[0] is False
    assert _is_safe_http_url("http://[::ffff:127.0.0.1]/")[0] is False
    assert _is_safe_http_url("http://169.254.169.254/latest/meta-data/")[0] is False
    assert _is_safe_http_url("file:///etc/passwd")[0] is False
    st = probe_playwright_status()
    assert "playwright_installed" in st
    assert "strategy" in st


def test_capabilities_registered_in_registry() -> None:
    ids = {c["capability_id"] for c in CAPABILITY_REGISTRY.list_capabilities()}
    for required in (
        "local.desktop.list_monitors",
        "local.desktop.list_windows",
        "local.desktop.manage_window",
        "local.desktop.inspect_ui",
        "local.desktop.click_element",
        "desktop.browser.navigate",
    ):
        assert required in ids


def test_coordinator_routes_window_command_to_windows_not_fedora(tmp_path: Path) -> None:
    import sqlite3
    import threading

    async def _run() -> None:
        db_path = tmp_path / "coord.db"
        coord = ConversationCoordinator(
            connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
            db_lock=threading.RLock(),
        )
        res = await coord.handle_utterance(
            conversation_id="conv-win",
            raw_transcript="Move Spotify to my second monitor",
            client_id="notch-1",
            surface="desktop_notch",
            origin_device_id="win-main",
            operating_system="windows",
            client_capabilities=["desktop_local"],
        )
        task = res.get("task") or res.get("active_task") or {}
        assert task.get("target_device_id") == "win-main"
        assert task.get("target_os") == "windows"
        steps = task.get("steps") or []
        assert steps and steps[0]["capability"] == "local.desktop.manage_window"
        assert steps[0]["args"]["target"] == "spotify"
        assert steps[0]["args"]["target_monitor"] == "second"
        assert steps[0]["executor_target"] == "desktop_local"

    asyncio.run(_run())
