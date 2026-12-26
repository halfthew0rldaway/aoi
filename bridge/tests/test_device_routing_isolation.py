"""Tests A–G & Fedora FileNotFoundError regression tests for Friday Device Routing & Isolation."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from conversation_coordinator import ConversationCoordinator
from device_routing import (
    DeviceRecord,
    authorize_device_tool,
    parse_explicit_device_override,
    resolve_execution_target,
)
from friday_chat import _select_tools_for_message
from friday_tools import FRIDAY_TOOL_SCHEMAS, execute_friday_tool
from snapshot_store import SnapshotStore
from tools.discovery import discover_tools


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "device_routing.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def _fedora_device(status: str = "connected") -> DeviceRecord:
    return DeviceRecord(
        device_id="fedora",
        device_name="Fedora Laptop",
        operating_system="linux",
        architecture="x86_64",
        hostname="fedora",
        client_type="friday_desktop_agent",
        connection_status=status,  # type: ignore[arg-type]
        available_capabilities=["desktop_local", "linux_shell"],
        registered_execution_adapters=["fedora_allowlisted_cli", "openclaw_fedora_rpc"],
    )


def test_a_b_c_d_windows_notch_affinity_and_fedora_isolation(tmp_path: Path) -> None:
    """
    Tests A, B, C, D:
      - Windows Notch session with Fedora ALSO connected.
      - Open Spotify -> Play Taylor Swift -> Open Word and write A B C D E F G.
      - Every task MUST target DESKTOP-BLEU (windows), NEVER Fedora!
    """
    coord = _make_coord(tmp_path)
    coord.register_device("conv-win", _fedora_device("connected"))

    async def _run() -> None:
        # Test A: Open Spotify
        r1 = await coord.handle_utterance(
            conversation_id="conv-win",
            raw_transcript="Open Spotify.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            device_name="Windows Desktop",
            operating_system="windows",
            architecture="x86_64",
            hostname="DESKTOP-BLEU",
            client_type="friday_notch",
        )
        t1 = r1["task"]
        assert t1 is not None
        assert t1["origin_device_id"] == "DESKTOP-BLEU"
        assert t1["target_device_id"] == "DESKTOP-BLEU"
        assert t1["target_os"] == "windows"
        assert t1["execution_scope"] == "local_desktop"
        assert "fedora" not in t1["target_device_id"].lower()
        assert "fedora" not in t1["selected_adapter"].lower()

        # Observation from matching Windows device confirms execution_device_confirmed
        await coord.submit_observation(
            conversation_id="conv-win",
            task_id=t1["task_id"],
            step_id="s1",
            device_id="DESKTOP-BLEU",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )
        assert coord.get_active_snapshot("conv-win")["active_task"]["execution_device_confirmed"] == "DESKTOP-BLEU"

        # Test B: Follow-up "Play Taylor Swift." stays on Spotify & DESKTOP-BLEU
        r2 = await coord.handle_utterance(
            conversation_id="conv-win",
            raw_transcript="Play Taylor Swift.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        t2 = r2["task"]
        assert t2["target_app"] == "Spotify"
        assert t2["target_device_id"] == "DESKTOP-BLEU"
        assert t2["target_os"] == "windows"
        assert t2["inherited_from_context"] is True
        assert t2["explicit_device_override"] is False

        # Test C: "Open Word and write A B C D E F G." stays on Windows Desktop
        r3 = await coord.handle_utterance(
            conversation_id="conv-win",
            raw_transcript="Open Word and write A B C D E F G.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        t3 = r3["task"]
        assert t3["target_app"] == "Microsoft Word"
        assert t3["target_device_id"] == "DESKTOP-BLEU"
        assert t3["target_os"] == "windows"
        assert "fedora" not in t3["selected_adapter"].lower()

        # Observation from mismatched Fedora device MUST be rejected!
        mismatch = await coord.submit_observation(
            conversation_id="conv-win",
            task_id=t3["task_id"],
            step_id=t3["steps"][0]["step_id"],
            device_id="fedora",
            observation={"ok": True, "summary": "wrong machine"},
        )
        assert mismatch["ok"] is False
        assert mismatch["error"] == "device_mismatch"

    asyncio.run(_run())


def test_e_explicit_remote_fedora_does_not_clobber_windows_default(tmp_path: Path) -> None:
    """
    Test E:
      - Windows Notch session with Fedora connected.
      - "Run this task on my Fedora laptop." -> routes to Fedora (`explicit_override=True`, `remote_device`).
      - Subsequent "Now open Spotify." -> returns cleanly to DESKTOP-BLEU (Windows)!
    """
    coord = _make_coord(tmp_path)
    coord.register_device("conv-e", _fedora_device("connected"))

    async def _run() -> None:
        await coord.handle_utterance(
            conversation_id="conv-e",
            raw_transcript="Open Chrome.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        r_fed = await coord.handle_utterance(
            conversation_id="conv-e",
            raw_transcript="Run this task on my Fedora laptop.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        t_fed = r_fed["task"]
        assert t_fed["target_device_id"] == "fedora"
        assert t_fed["target_os"] == "linux"
        assert t_fed["execution_scope"] == "remote_device"
        assert t_fed["explicit_device_override"] is True

        # Follow-up without mentioning Fedora -> returns to Windows origin!
        r_back = await coord.handle_utterance(
            conversation_id="conv-e",
            raw_transcript="Now open Spotify.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        t_back = r_back["task"]
        assert t_back["target_device_id"] == "DESKTOP-BLEU"
        assert t_back["target_os"] == "windows"
        assert t_back["execution_scope"] == "local_desktop"

    asyncio.run(_run())


def test_f_windows_disconnected_never_falls_back_to_fedora(tmp_path: Path) -> None:
    """
    Test F:
      - Disconnect Windows execution agent while Fedora stays online.
      - Issue Windows desktop command -> MUST report Windows Desktop unavailable and NOT redirect to Fedora!
    """
    coord = _make_coord(tmp_path)
    coord.register_device("conv-f", _fedora_device("connected"))
    win_dev = DeviceRecord(
        device_id="DESKTOP-BLEU",
        device_name="Windows Desktop",
        operating_system="windows",
        client_type="friday_notch",
        connection_status="offline",
        available_capabilities=["desktop_local"],
    )
    coord.register_device("conv-f", win_dev)

    async def _run() -> None:
        r = await coord.handle_utterance(
            conversation_id="conv-f",
            raw_transcript="Open Spotify.",
            client_id="",
            surface="desktop_notch",
            client_capabilities=[],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        assert r["task"] is None
        msg = r["dialogue"]["display_text"]
        assert "unavailable" in msg.lower()
        assert "not been redirected" in msg.lower()
        assert r["device_routing"]["blocked"] is True
        assert r["device_routing"]["target_device_id"] == "DESKTOP-BLEU"
        assert r["device_routing"]["target_device_id"] != "fedora"

    asyncio.run(_run())


def test_g_quoted_fedora_and_tool_selection_isolation(tmp_path: Path) -> None:
    """
    Test G + Tool Selection & Discovery Isolation:
      - Quoted literal `Write "Fedora" in Word` must NOT trigger Fedora device override!
      - `_select_tools_for_message` from `desktop_notch` NEVER selects `control_fedora`
        even for "control desktop" / "open on desktop" / "restart pc".
      - `discover_tools` hides `control_fedora` when `origin_os="windows"` unless query names fedora.
    """
    assert parse_explicit_device_override('Write "Fedora" in Word') is None
    assert parse_explicit_device_override("Run this command on my Fedora laptop") == "fedora"

    notch_tools = _select_tools_for_message(
        FRIDAY_TOOL_SCHEMAS,
        "control desktop and open Spotify on desktop",
        voice_mode=True,
        client_surface="desktop_notch",
        device_id="DESKTOP-BLEU",
    )
    names = {s["function"]["name"] for s in notch_tools}
    assert "control_fedora" not in names
    assert "desktop_action" in names

    # Explicit Fedora request from Notch DOES expose control_fedora
    fed_tools = _select_tools_for_message(
        FRIDAY_TOOL_SCHEMAS,
        "control fedora glass_status",
        voice_mode=False,
        client_surface="desktop_notch",
        device_id="DESKTOP-BLEU",
    )
    assert "control_fedora" in {s["function"]["name"] for s in fed_tools}

    # Dynamic discovery filters control_fedora out for Windows turns unless query names fedora
    payload_win, _ = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="media volume lock desktop",
        domain="devices",
        origin_os="windows",
    )
    assert "control_fedora" not in {d["name"] for d in payload_win["discovered"]}


def test_fedora_tool_blocks_windows_cross_device_and_handles_missing_binary_without_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verifies independently:
      1. `control_fedora` called from Windows Notch without explicit Fedora instruction is BLOCKED.
      2. When explicitly targeting Fedora on a non-Fedora host with no `openclaw` binary,
         `control_fedora` returns structured `remote_adapter_unavailable` JSON — NEVER throws raw FileNotFoundError!
    """
    store = SnapshotStore(tmp_path)

    async def _run() -> None:
        # 1. Cross-device guard blocks Windows -> control_fedora
        blocked_raw = await execute_friday_tool(
            "control_fedora",
            {"action": "media_play_pause"},
            store,
            user_message="Pause the music",
            origin_device_id="DESKTOP-BLEU",
            origin_os="windows",
            client_surface="desktop_notch",
        )
        blocked = json.loads(blocked_raw)
        assert blocked["ok"] is False
        assert blocked["error"] == "cross_device_blocked"
        assert blocked["origin_device_id"] == "DESKTOP-BLEU"

        # 2. Explicit Fedora call on non-Fedora host without openclaw -> clean JSON, zero FileNotFoundError crash!
        monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
        monkeypatch.delenv("FRIDAY_DISABLE_LIVE_PROBES", raising=False)
        import friday_tools
        import device_routing

        monkeypatch.setattr(device_routing, "is_running_on_fedora_host", lambda: False)
        monkeypatch.setattr(friday_tools, "_find_openclaw_bin", lambda: None)

        async def _fake_nodes(_nodes: Any) -> list[dict[str, Any]]:
            return [{"name": "fedora", "online": True, "os": "linux"}]

        monkeypatch.setattr(friday_tools, "probe_tailscale_nodes", _fake_nodes)

        res_raw = await execute_friday_tool(
            "control_fedora",
            {"action": "media_play_pause"},
            store,
            user_message="Pause music on my Fedora laptop",
            origin_device_id="DESKTOP-BLEU",
            origin_os="windows",
            client_surface="desktop_notch",
        )
        res = json.loads(res_raw)
        assert res["ok"] is False
        assert res["error"] in {"remote_adapter_unavailable", "missing_binary"}
        assert "FileNotFoundError" not in res_raw

        # 3. Direct Fedora-host execution encountering missing binary -> clean missing_binary JSON, zero crash!
        monkeypatch.setattr(device_routing, "is_running_on_fedora_host", lambda: True)

        async def _raise_fnf(*args: Any, **kwargs: Any) -> Any:
            raise FileNotFoundError(2, "No such file or directory", "/usr/bin/playerctl")

        monkeypatch.setattr(asyncio, "create_subprocess_exec", _raise_fnf)

        fnf_raw = await execute_friday_tool(
            "control_fedora",
            {"action": "media_play_pause"},
            store,
            user_message="Pause music on my Fedora laptop",
            origin_device_id="fedora",
            origin_os="linux",
            client_surface="fedora_agent",
        )
        fnf = json.loads(fnf_raw)
        assert fnf["ok"] is False
        assert fnf["error"] == "missing_binary"
        assert fnf["binary"] == "/usr/bin/playerctl"

    asyncio.run(_run())
