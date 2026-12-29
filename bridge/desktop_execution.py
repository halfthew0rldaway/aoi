"""Unified Desktop Execution Infrastructure, Stage Profiler & Optional Visual Fallback.

Architectural ownership:
- AOI / Friday (`conversation_coordinator.py`) remains the SINGLE authoritative owner of
  conversation history, authorization, memory, and task lifecycle.
- This module defines reusable UFO²-inspired hybrid execution contracts (`desktop.*`),
  deterministic natural-language window/monitor intent parsing (zero unnecessary LLM calls!),
  stage-level latency instrumentation, and strictly optional adapters for:
    * OmniParser HTTP fallback (`OMNIPARSER_ENDPOINT`, OFF by default; zero AGPL weights bundled)
    * External UFO²/MCP adapter (`UFO2_MCP_ENDPOINT`, OFF by default; zero competing orchestrator)
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

# Canonical internal desktop service operations (mapped cleanly onto native Rust / Playwright).
DESKTOP_OPERATIONS: tuple[str, ...] = (
    "desktop.inspect",
    "desktop.capture",
    "desktop.list_monitors",
    "desktop.list_windows",
    "desktop.activate_window",
    "desktop.launch_application",
    "desktop.move_window",
    "desktop.maximize_window",
    "desktop.click_element",
    "desktop.type_text",
    "desktop.read_accessible_content",
    "desktop.execute_workflow",
    "desktop.verify_action",
    "desktop.cancel_task",
)

# Hybrid execution precedence inspired by Microsoft UFO² (structured APIs before pixels).
EXECUTION_PRECEDENCE: tuple[str, ...] = (
    "native_app_api_or_com",       # 1. Word COM, Spotify URI + GSMTC, CoreAudio
    "windows_ui_automation",       # 2. In-process Rust COM IUIAutomation
    "win32_window_management",     # 3. SetWindowPos / ShowWindow / EnumDisplayMonitors
    "playwright_browser_dom",      # 4. Accessible DOM interaction (Playwright)
    "visual_fallback_ocr_or_omni", # 5. RapidOCR + optional OmniParser HTTP adapter
    "guarded_keyboard_mouse",      # 6. Stale-geometry-validated SendInput fallback
)

COMPATIBILITY_MATRIX: dict[str, dict[str, Any]] = {
    "ufo3_galaxy": {
        "license": "MIT",
        "decision": "pattern_reuse_only",
        "reason": (
            "UFO3 Galaxy ConstellationClient/ConstellationAgent introduces a competing "
            "multi-device DAG orchestrator. Friday keeps ConversationCoordinator authoritative "
            "and reuses Galaxy capability-profile and MCP boundary concepts via device_routing.py."
        ),
    },
    "ufo2_windows": {
        "license": "MIT",
        "decision": "native_rust_equivalent_plus_optional_mcp",
        "reason": (
            "UFO2 hybrid GUI/API precedence is implemented natively in Rust "
            "(desktop_automation.rs + window_manager.rs + desktop_vision.rs) for sub-50ms "
            "deterministic latency, with optional external MCP delegation via UFO2_MCP_ENDPOINT."
        ),
    },
    "miniskydive": {
        "license": "Apache-2.0",
        "decision": "pattern_reuse_and_optional_loopback_integration",
        "reason": (
            "Upstream MiG-NJU/MiniSkydive v0.2.1 (Windows preview) informs Friday's System 1 "
            "(fast deterministic) vs System 2 (selective visual reasoning) split, decoupled "
            "perception-action loop, and barge-in interruption model. Existing Friday "
            "ConversationCoordinator remains the single authoritative orchestrator."
        ),
    },
    "playwright": {
        "license": "Apache-2.0",
        "decision": "integrated_lazy_adapter",
        "reason": (
            "Reuses installed playwright Python package via browser_automation.py with "
            "channel='chrome' / connect_over_cdp / D:-drive browser path (avoids C: disk pressure)."
        ),
    },
    "omniparser_v2": {
        "license": "split (AGPL-3.0 icon_detect YOLO / MIT icon_caption Florence-2)",
        "decision": "optional_external_http_only",
        "reason": (
            "Disabled by default: no AGPL weights bundled, CPU-only torch on this host (~30s/frame), "
            "and C: has low free disk space. Configure OMNIPARSER_ENDPOINT when running externally on GPU."
        ),
    },
    "windows_capture": {
        "license": "OS-native",
        "decision": "native_gdi_wic_with_wgc_ready_interface",
        "reason": (
            "Uses Win32 GDI BitBlt/PrintWindow + native Windows Imaging Component JPEG encoding "
            "with zero external crates, adaptive change detection, and mixed-DPI negative-origin support."
        ),
    },
}


@dataclass
class StageTiming:
    stage: str
    started_ms: float
    duration_ms: float = 0.0
    ok: bool = True
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "duration_ms": round(self.duration_ms, 2),
            "ok": self.ok,
            "detail": self.detail,
        }


@dataclass
class StageProfiler:
    """Lightweight stage-level latency profiler attached to desktop task runs."""

    task_id: str
    stages: list[StageTiming] = field(default_factory=list)
    _active: dict[str, float] = field(default_factory=dict, repr=False)

    def start(self, stage: str) -> None:
        self._active[stage] = time.perf_counter() * 1000.0

    def finish(self, stage: str, *, ok: bool = True, detail: str = "") -> float:
        now = time.perf_counter() * 1000.0
        started = self._active.pop(stage, now)
        dur = max(0.0, now - started)
        self.stages.append(StageTiming(stage=stage, started_ms=started, duration_ms=dur, ok=ok, detail=detail))
        return dur

    def summary(self) -> dict[str, Any]:
        total = sum(s.duration_ms for s in self.stages)
        return {
            "task_id": self.task_id,
            "total_ms": round(total, 2),
            "stages": [s.to_dict() for s in self.stages],
        }


@dataclass
class DesktopTaskContract:
    """Required execution contract carried by every desktop automation task."""

    conversation_id: str
    task_id: str
    origin_device_id: str
    target_device_id: str
    target_application: str
    capability_id: str
    execution_adapter: str
    authorization_context: dict[str, Any] = field(default_factory=dict)
    expected_outcome: str = ""
    verification_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class WindowCommandIntent:
    """Deterministic parse result for native window/monitor commands (zero LLM calls)."""

    action: str  # "maximize" | "minimize" | "restore" | "move_to_monitor" | "snap" | "activate" | "list_monitors" | "list_windows" | "inspect_ui"
    target_app: str = ""
    target_monitor: str = ""
    snap: str = ""
    human_label: str = ""
    progress_text: str = ""


_KNOWN_APPS: tuple[tuple[str, str], ...] = (
    ("google chrome", "chrome"),
    ("chrome", "chrome"),
    ("microsoft edge", "msedge"),
    ("edge", "msedge"),
    ("firefox", "firefox"),
    ("spotify", "spotify"),
    ("microsoft word", "winword"),
    ("word", "winword"),
    ("microsoft excel", "excel"),
    ("excel", "excel"),
    ("microsoft powerpoint", "powerpnt"),
    ("powerpoint", "powerpnt"),
    ("vs code", "code"),
    ("vscode", "code"),
    ("visual studio code", "code"),
    ("discord", "discord"),
    ("explorer", "explorer"),
    ("file explorer", "explorer"),
    ("windows settings", "settings"),
    ("settings", "settings"),
    ("notepad", "notepad"),
    ("terminal", "windowsterminal"),
    ("windows terminal", "windowsterminal"),
    ("telegram", "telegram"),
    ("obs", "obs64"),
)

_MONITOR_PAT = (
    r"(?:my\s+)?(?P<mon>"
    r"primary(?:\s+(?:display|monitor|screen))?|"
    r"main(?:\s+(?:display|monitor|screen))?|"
    r"second(?:ary)?(?:\s+(?:display|monitor|screen))?|"
    r"other(?:\s+(?:display|monitor|screen))?|"
    r"third(?:\s+(?:display|monitor|screen))?|"
    r"left(?:\s+(?:display|monitor|screen))?|"
    r"right(?:\s+(?:display|monitor|screen))?|"
    r"above(?:\s+(?:display|monitor|screen))?|"
    r"below(?:\s+(?:display|monitor|screen))?|"
    r"portrait(?:\s+(?:display|monitor|screen))?|"
    r"landscape(?:\s+(?:display|monitor|screen))?|"
    r"(?:display|monitor|screen)\s+(?:one|two|three|1|2|3)"
    r")"
)


def _normalize_monitor_phrase(raw: str) -> str:
    low = " ".join((raw or "").strip().lower().split())
    low = low.replace(" one", " 1").replace(" two", " 2").replace(" three", " 3")
    for token in ("primary", "main", "second", "secondary", "other", "third", "left", "right", "above", "below", "portrait", "landscape"):
        if token in low:
            return token
    m = re.search(r"(\d+)", low)
    if m:
        return f"display {m.group(1)}"
    return low


def _extract_app_name(text: str, active_app: str = "") -> str:
    low = text.lower()
    if re.search(r"\b(this|current|active)\s+window\b", low) or re.search(r"\bthis\s+app\b", low):
        return active_app or "active"
    for phrase, exe in _KNOWN_APPS:
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            return exe
    return active_app or "active"


def _friendly_app_label(exe: str) -> str:
    mapping = {
        "chrome": "Chrome",
        "msedge": "Edge",
        "firefox": "Firefox",
        "spotify": "Spotify",
        "winword": "Word",
        "code": "VS Code",
        "discord": "Discord",
        "explorer": "File Explorer",
        "notepad": "Notepad",
        "windowsterminal": "Terminal",
        "active": "active window",
    }
    return mapping.get(exe.lower(), exe.capitalize() if exe else "window")


def _friendly_monitor_phrase(mon: str) -> str:
    low = (mon or "").strip().lower()
    mapping = {
        "primary": "your primary display",
        "main": "your primary display",
        "second": "your second monitor",
        "secondary": "your second monitor",
        "other": "your other monitor",
        "third": "your third monitor",
        "left": "your left monitor",
        "right": "your right monitor",
        "above": "your upper monitor",
        "below": "your lower monitor",
        "portrait": "your portrait monitor",
        "landscape": "your landscape monitor",
    }
    return mapping.get(low, mon or "your display")


def parse_window_or_monitor_command(text: str, active_app: str = "") -> WindowCommandIntent | None:
    """Fast deterministic parser for multi-monitor & native Win32 window commands.

    Returns None when the utterance is not a window/monitor management command.
    Never matches Fedora-only phrases (cross-device isolation handled separately).
    """
    clean = " ".join((text or "").strip().split())
    low = clean.lower()
    if not low or "fedora" in low:
        return None

    # 1. Monitor list / inspect ("list monitors", "show all displays", "preview all displays")
    if re.search(r"\b(list|show|detect|check|preview)\b.*\b(monitors|displays|screens)\b", low) and "move" not in low and "put" not in low and "open" not in low:
        return WindowCommandIntent(
            action="list_monitors",
            human_label="Inspect connected displays",
            progress_text=f"Checking your connected displays…",
        )

    # 2. What's running/open on a specific display ("what is open on display 2", "show the right monitor")
    m_whats = re.search(
        rf"(?:what(?:'s| is)\s+(?:open|running)\s+on|show\s+me\s+what(?:'s| is)\s+(?:open|running)\s+on|look\s+at|show)\s+(?:the\s+)?{_MONITOR_PAT}",
        low,
    )
    if m_whats and "move" not in low and "put" not in low and not re.search(r"^(?:please\s+)?open\b", low):
        mon = _normalize_monitor_phrase(m_whats.group("mon"))
        return WindowCommandIntent(
            action="list_windows",
            target_monitor=mon,
            human_label=f"Inspect {mon}",
            progress_text=f"Checking what's open on {_friendly_monitor_phrase(mon)}…",
        )

    # 3. Snap left/right/top/bottom half ("put Word on the left half of my main display", "snap Chrome left")
    m_snap = re.search(r"\b(left|right|top|bottom)\s+(?:half|side)\b", low)
    if not m_snap and re.search(r"\b(snap|tile|dock)\b", low):
        m_snap = re.search(r"\b(left|right|top|bottom)\b", low)
    if m_snap and re.search(r"\b(put|snap|move|dock|place|tile)\b", low):
        snap_side = m_snap.group(1)
        m_mon = re.search(rf"(?:of|on)\s+(?:the\s+)?{_MONITOR_PAT}", low[m_snap.end():])
        mon = _normalize_monitor_phrase(m_mon.group("mon")) if m_mon else ""
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        mon_label = _friendly_monitor_phrase(mon) if mon else "its current monitor"
        return WindowCommandIntent(
            action="snap",
            target_app=app,
            target_monitor=mon,
            snap=f"{snap_side}_half",
            human_label=f"Snap {friendly} {snap_side}" + (f" on {mon}" if mon else ""),
            progress_text=f"Snapping {friendly} to the {snap_side} half of {mon_label}…",
        )

    # 4. Move window to monitor ("move Spotify to my second monitor", "move this window to the right monitor")
    m_move = re.search(rf"\b(?:move|send|put|drag|shift)\b.+?\b(?:to|onto|on)\s+(?:the\s+)?{_MONITOR_PAT}", low)
    if m_move:
        mon = _normalize_monitor_phrase(m_move.group("mon"))
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="move_to_monitor",
            target_app=app,
            target_monitor=mon,
            human_label=f"Move {friendly} to {mon}",
            progress_text=f"Moving {friendly} to {_friendly_monitor_phrase(mon)}…",
        )

    # 5. Maximize / minimize / shrink / enlarge / close / restore
    if re.match(r"^(?:(?:please|now|can\s+you|could\s+you)\s+)*maximize\b", low):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="maximize",
            target_app=app,
            human_label=f"Maximize {friendly}",
            progress_text=f"Maximizing {friendly}…",
        )
    if re.match(r"^(?:(?:please|now|can\s+you|could\s+you)\s+)*minimize\b", low):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="minimize",
            target_app=app,
            human_label=f"Minimize {friendly}",
            progress_text=f"Minimizing {friendly}…",
        )
    if re.search(
        r"^(?:(?:please|now|can\s+you|could\s+you|actually)\s*,?\s*)*(?:make\s+(?:it|that|this(?:\s+window)?|[a-z0-9 ]{2,20})\s+smaller|shrink\s+(?:it|that|this(?:\s+window)?|[a-z0-9 ]{2,20})|resize\s+(?:it|this(?:\s+window)?)\s+smaller)\s*[.!?]*$",
        low,
    ):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="shrink",
            target_app=app,
            human_label=f"Make {friendly} smaller",
            progress_text=f"Making {friendly} smaller…",
        )
    if re.search(
        r"^(?:(?:please|now|can\s+you|could\s+you|actually)\s*,?\s*)*(?:make\s+(?:it|that|this(?:\s+window)?|[a-z0-9 ]{2,20})\s+(?:bigger|larger)|enlarge\s+(?:it|that|this(?:\s+window)?|[a-z0-9 ]{2,20})|resize\s+(?:it|this(?:\s+window)?)\s+(?:bigger|larger))\s*[.!?]*$",
        low,
    ):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="enlarge",
            target_app=app,
            human_label=f"Make {friendly} bigger",
            progress_text=f"Making {friendly} bigger…",
        )
    if re.match(
        r"^(?:(?:please|now|can\s+you|could\s+you|actually)\s*,?\s*)*(?:close|quit|exit)\s+(?:it|that|this(?:\s+(?:window|app))?|(?:google\s+)?chrome|spotify|(?:microsoft\s+)?word|edge|firefox|discord|notepad|terminal|vs\s*code|file\s+explorer)\s*[.!?]*$",
        low,
    ) and "tab" not in low:
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="close",
            target_app=app,
            human_label=f"Close {friendly}",
            progress_text=f"Closing {friendly}…",
        )
    if re.search(r"\b(?:restore|put|move)\b.*\b(?:previous|original|last)\s+(?:position|place|bounds|monitor|display|screen)\b", low) or re.search(r"\bput\b.+\bback\b", low):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="restore_previous",
            target_app=app,
            human_label=f"Restore {friendly} position",
            progress_text=f"Restoring {friendly} to its previous position…",
        )
    if re.match(r"^(?:please\s+)?restore\b", low) and "tab" not in low and "backup" not in low:
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="restore",
            target_app=app,
            human_label=f"Restore {friendly}",
            progress_text=f"Restoring {friendly}…",
        )

    # 6. Inspect visible UI controls ("inspect controls in Word", "inspect active window")
    if re.search(r"\b(inspect|scan)\b.*\b(ui|controls|buttons|window|screen)\b", low):
        app = _extract_app_name(low, active_app)
        friendly = _friendly_app_label(app)
        return WindowCommandIntent(
            action="inspect_ui",
            target_app=app,
            human_label=f"Inspect {friendly} UI",
            progress_text=f"Reading UI Automation tree for {friendly}…",
        )

    return None


def get_optional_external_adapters_status() -> dict[str, Any]:
    """Report optional external UFO²/MCP and OmniParser adapter availability without loading them."""
    omni_url = (os.getenv("OMNIPARSER_ENDPOINT") or "").strip()
    ufo2_mcp_url = (os.getenv("UFO2_MCP_ENDPOINT") or "").strip()
    return {
        "omniparser": {
            "enabled": bool(omni_url),
            "endpoint_configured": bool(omni_url),
            "license_note": "icon_detect YOLO is AGPL-3.0; external opt-in HTTP only",
        },
        "ufo2_mcp": {
            "enabled": bool(ufo2_mcp_url),
            "endpoint_configured": bool(ufo2_mcp_url),
            "role": "optional_external_adapter",
        },
        "execution_precedence": list(EXECUTION_PRECEDENCE),
        "operations": list(DESKTOP_OPERATIONS),
    }


async def invoke_optional_omniparser(
    image_base64: str,
    *,
    timeout_s: float = 12.0,
) -> dict[str, Any]:
    """Call an explicitly configured external OmniParser HTTP endpoint as visual fallback.

    Never downloads or runs AGPL YOLO weights inside Friday, and never sends frames
    anywhere unless OMNIPARSER_ENDPOINT is explicitly set by the user.
    """
    endpoint = (os.getenv("OMNIPARSER_ENDPOINT") or "").strip()
    if not endpoint:
        return {
            "ok": False,
            "available": False,
            "elements": [],
            "reason": "OMNIPARSER_ENDPOINT is not configured (using native UIA + OCR fallback).",
        }
    import httpx

    t0 = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            resp = await client.post(endpoint, json={"base64_image": image_base64})
            resp.raise_for_status()
            payload = resp.json()
            return {
                "ok": True,
                "available": True,
                "elements": payload.get("parsed_content_list") or payload.get("elements") or [],
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            }
    except Exception as exc:
        return {
            "ok": False,
            "available": True,
            "elements": [],
            "reason": f"OmniParser endpoint error: {type(exc).__name__}",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
