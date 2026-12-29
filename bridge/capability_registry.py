"""Unified Capability Registry & Deterministic Execution Strategy Selector.

Audits real supported desktop/bridge operations (zero fake capabilities),
enforces execution-path precedence, forbids silent browser substitution when
an application-specific target was requested, and supplies honest limitation
diagnostics only after inspecting registered adapters and runtime availability.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class CapabilitySpec:
    capability_id: str
    operation: str
    target_app: str
    adapter: str
    executor_target: str  # "desktop_local" | "bridge"
    permissions: tuple[str, ...]
    input_schema: dict[str, str]
    expected_result: str
    verification_method: str
    timeout_sec: float = 15.0
    risk_class: str = "low_risk"  # "low_risk" | "sensitive"
    requires_protocol: str | None = None
    requires_com_progid: str | None = None
    execution_mode: str = "native_desktop"  # "native_desktop" | "browser" | "bridge"
    forbidden_fallbacks: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["permissions"] = list(self.permissions)
        d["forbidden_fallbacks"] = list(self.forbidden_fallbacks)
        d["limitations"] = list(self.limitations)
        return d


@dataclass
class ExecutionStrategyResult:
    selected: CapabilitySpec | None
    precedence_tier: str
    target_app: str
    operation: str
    available: bool
    reason: str
    limitation_explanation: str = ""
    missing_permissions: list[str] = field(default_factory=list)
    alternatives: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "capability_id": self.selected.capability_id if self.selected else None,
            "adapter": self.selected.adapter if self.selected else None,
            "precedence_tier": self.precedence_tier,
            "target_app": self.target_app,
            "operation": self.operation,
            "available": self.available,
            "reason": self.reason,
            "limitation_explanation": self.limitation_explanation,
            "missing_permissions": list(self.missing_permissions),
            "alternatives": list(self.alternatives),
        }


# Canonical registry of ACTUALLY IMPLEMENTED capabilities across Friday Desktop & AOI Bridge.
# Never register unimplemented operations here.
_CAPABILITIES: tuple[CapabilitySpec, ...] = (
    # ── Spotify ───────────────────────────────────────────────────────────────
    CapabilitySpec(
        capability_id="local.launch_app",
        operation="launch_app",
        target_app="*",
        adapter="win32_app_registry",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"query": "string", "folder": "optional string"},
        expected_result="Application process running and window focused",
        verification_method="process_spawn_or_window_focus",
        timeout_sec=10.0,
    ),
    CapabilitySpec(
        capability_id="local.spotify.play",
        operation="play_media",
        target_app="Spotify",
        adapter="spotify_desktop_uia_and_gsmtc",
        executor_target="desktop_local",
        permissions=("local_actions", "media_sessions"),
        input_schema={"query": "string", "uri": "optional spotify: URI", "artist": "optional string", "track_hint": "optional string"},
        expected_result="Requested media playing inside Spotify desktop app",
        verification_method="windows_gsmtc_playback_state",
        timeout_sec=16.0,
        requires_protocol="spotify",
        execution_mode="native_desktop",
        forbidden_fallbacks=("browser_search", "browser_open_url", "bridge.web.search", "external_catalog_as_playback"),
        limitations=(
            "Searches inside Spotify desktop via UI Automation (with OCR fallback when needed) and verifies via GSMTC.",
        ),
    ),
    CapabilitySpec(
        capability_id="local.spotify.search",
        operation="search_media",
        target_app="Spotify",
        adapter="spotify_desktop_uia_search",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"query": "string"},
        expected_result="Query typed inside Spotify desktop search field with visible results observed",
        verification_method="spotify_uia_search_results",
        timeout_sec=14.0,
        requires_protocol="spotify",
        execution_mode="native_desktop",
        forbidden_fallbacks=("browser_search", "browser_open_url", "bridge.web.search", "external_catalog_as_search"),
        limitations=(
            "Operates the installed Spotify desktop search field directly; never substitutes web search.",
        ),
    ),
    CapabilitySpec(
        capability_id="local.media.status",
        operation="media_status",
        target_app="Spotify",
        adapter="windows_gsmtc_media_status",
        executor_target="desktop_local",
        permissions=("media_sessions",),
        input_schema={"target_app": "optional string"},
        expected_result="Live GSMTC playback status read from Spotify",
        verification_method="windows_gsmtc_state_readback",
        timeout_sec=5.0,
        execution_mode="native_desktop",
    ),
    CapabilitySpec(
        capability_id="local.media_control",
        operation="media_control",
        target_app="Spotify",
        adapter="windows_gsmtc_media_control",
        executor_target="desktop_local",
        permissions=("media_sessions",),
        input_schema={"action": "play_pause|pause|resume|next|previous", "target_app": "optional string"},
        expected_result="Media playback state updated in active player",
        verification_method="windows_gsmtc_state_check",
        timeout_sec=6.0,
    ),
    CapabilitySpec(
        capability_id="local.volume",
        operation="volume_control",
        target_app="*",
        adapter="windows_core_audio",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"delta": "optional int", "level": "optional int", "muted": "optional bool"},
        expected_result="System volume updated",
        verification_method="core_audio_readback",
        timeout_sec=4.0,
    ),
    # ── Microsoft Word ────────────────────────────────────────────────────────
    CapabilitySpec(
        capability_id="local.word.create_doc",
        operation="create_document",
        target_app="Microsoft Word",
        adapter="win32_word_com",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"title": "optional string"},
        expected_result="New Microsoft Word document active and visible",
        verification_method="word_com_document_count_and_name",
        timeout_sec=18.0,
        requires_com_progid="Word.Application",
        limitations=("Blocked if Word displays a modal activation or license dialog.",),
    ),
    CapabilitySpec(
        capability_id="local.word.write_text",
        operation="write_text",
        target_app="Microsoft Word",
        adapter="win32_word_com",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"text": "string", "replace": "optional bool"},
        expected_result="Exact requested text inserted into active Word document",
        verification_method="word_com_content_readback",
        timeout_sec=18.0,
        requires_com_progid="Word.Application",
        forbidden_fallbacks=("browser_search",),
        limitations=("Requires Microsoft Word desktop with COM automation accessible.",),
    ),
    CapabilitySpec(
        capability_id="local.word.read_content",
        operation="read_document",
        target_app="Microsoft Word",
        adapter="win32_word_com",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={},
        expected_result="Active Word document content read",
        verification_method="word_com_content_readback",
        timeout_sec=12.0,
        requires_com_progid="Word.Application",
    ),
    CapabilitySpec(
        capability_id="local.word.save_doc",
        operation="save_document",
        target_app="Microsoft Word",
        adapter="win32_word_com",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"file_name": "optional string"},
        expected_result="Word document saved to disk",
        verification_method="word_com_saved_flag_and_file_exists",
        timeout_sec=15.0,
        requires_com_progid="Word.Application",
    ),
    # ── Google Chrome / Browser ───────────────────────────────────────────────
    CapabilitySpec(
        capability_id="local.browser.search",
        operation="browser_search",
        target_app="Google Chrome",
        adapter="chrome_url_and_web_search",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"query": "string", "url": "string", "browser": "optional string"},
        expected_result="Search opened in Chrome with structured results captured for follow-up",
        verification_method="browser_launch_and_result_capture",
        timeout_sec=12.0,
        execution_mode="browser",
    ),
    CapabilitySpec(
        capability_id="local.open_url",
        operation="open_url",
        target_app="Google Chrome",
        adapter="win32_browser_url",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"url": "https:// URL", "browser": "optional string"},
        expected_result="URL opened in Chrome",
        verification_method="browser_tab_dispatch",
        timeout_sec=10.0,
        execution_mode="browser",
    ),
    CapabilitySpec(
        capability_id="bridge.web.search",
        operation="web_search_results",
        target_app="Google Chrome",
        adapter="aoi_web_intel_search",
        executor_target="bridge",
        permissions=(),
        input_schema={"query": "string"},
        expected_result="Ranked web search results with verified URLs",
        verification_method="non_empty_results",
        timeout_sec=15.0,
        execution_mode="browser",
    ),
    CapabilitySpec(
        capability_id="bridge.web.read_page",
        operation="read_page",
        target_app="Google Chrome",
        adapter="aoi_web_intel_fetch",
        executor_target="bridge",
        permissions=(),
        input_schema={"url": "https:// URL"},
        expected_result="Extracted page content and concise summary",
        verification_method="extracted_text_non_empty",
        timeout_sec=18.0,
        execution_mode="browser",
        limitations=(
            "Reads public pages and active workflow URLs; authenticated private tabs require explicit browser permission.",
        ),
    ),
    # ── General Windows Desktop Automation ────────────────────────────────────
    CapabilitySpec(
        capability_id="local.desktop.focus_window",
        operation="activate_app",
        target_app="*",
        adapter="win32_window_focus",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"app_query": "string"},
        expected_result="Target application window restored and brought to foreground",
        verification_method="foreground_hwnd_check",
        timeout_sec=6.0,
    ),
    CapabilitySpec(
        capability_id="local.desktop.type_text",
        operation="type_text",
        target_app="*",
        adapter="win32_sendinput_unicode",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"text": "string", "target_app": "optional string"},
        expected_result="Unicode text entered into focused target application",
        verification_method="foreground_focus_and_sendinput_count",
        timeout_sec=10.0,
        limitations=("Refuses elevated/UAC/credential prompts for OS security.",),
    ),
    CapabilitySpec(
        capability_id="local.desktop.list_monitors",
        operation="list_monitors",
        target_app="*",
        adapter="win32_enum_display_monitors",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={},
        expected_result="Connected monitors, DPI scale, orientation, and virtual desktop bounds",
        verification_method="win32_monitor_enumeration",
        timeout_sec=4.0,
    ),
    CapabilitySpec(
        capability_id="local.desktop.list_windows",
        operation="list_windows",
        target_app="*",
        adapter="win32_enum_windows",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"target_monitor": "optional string"},
        expected_result="Visible application windows with owning monitor and bounds",
        verification_method="win32_window_enumeration",
        timeout_sec=5.0,
    ),
    CapabilitySpec(
        capability_id="local.desktop.manage_window",
        operation="manage_window",
        target_app="*",
        adapter="win32_window_manager",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={
            "target": "string",
            "action": "activate|maximize|minimize|restore|move_to_monitor|snap|resize|close",
            "target_monitor": "optional string",
            "snap": "optional string",
        },
        expected_result="Window moved, snapped, resized, or state-changed on target monitor",
        verification_method="win32_get_window_rect_and_monitor_readback",
        timeout_sec=6.0,
    ),
    CapabilitySpec(
        capability_id="local.desktop.inspect_ui",
        operation="inspect_ui",
        target_app="*",
        adapter="win32_inproc_uia",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"target": "optional string", "max_nodes": "optional int"},
        expected_result="Structured UI Automation controls with bounds (passwords redacted)",
        verification_method="uia_tree_walk_and_rect_fingerprint",
        timeout_sec=6.0,
    ),
    CapabilitySpec(
        capability_id="local.desktop.click_element",
        operation="click_element",
        target_app="*",
        adapter="win32_inproc_uia_or_guarded_click",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"target": "string", "element": "string", "expected_fingerprint": "optional string"},
        expected_result="Target UI control invoked via UIA or stale-checked coordinates",
        verification_method="uia_invoke_or_fingerprint_validated_input",
        timeout_sec=6.0,
        limitations=("Aborts automatically if window moved or resized after inspection.",),
    ),
    CapabilitySpec(
        capability_id="local.desktop.capture_frame",
        operation="capture_frame",
        target_app="*",
        adapter="win32_gdi_wic_capture",
        executor_target="desktop_local",
        permissions=("screen_capture",),
        input_schema={"target_kind": "monitor|all|window", "target_id": "string", "force": "optional bool"},
        expected_result="Frame metadata (frame_id, bounds, change_ratio, cursor) linked to DesktopVisionService",
        verification_method="capture_authorization_and_frame_generation",
        timeout_sec=6.0,
        limitations=("Requires explicit capture authorization; blocked on lock screen / secure desktop.",),
    ),
    CapabilitySpec(
        capability_id="local.desktop.dispatch_input",
        operation="dispatch_input",
        target_app="*",
        adapter="win32_send_input_guarded",
        executor_target="desktop_local",
        permissions=("direct_control",),
        input_schema={
            "action": "click|double_click|right_click|move|drag|scroll|key_tap|hotkey|type_text",
            "x": "optional int",
            "y": "optional int",
            "end_x": "optional int",
            "end_y": "optional int",
            "expected_hwnd": "optional int",
            "expected_fingerprint": "optional string",
        },
        expected_result="Guarded Win32 mouse/keyboard input dispatched only under Direct Control lease",
        verification_method="post_action_observation_and_rect_fingerprint",
        timeout_sec=6.0,
        risk_class="sensitive",
        limitations=("Blocked in Observe/Assist modes, on secure desktop, or when geometry fingerprint is stale.",),
    ),
    CapabilitySpec(
        capability_id="desktop.browser.navigate",
        operation="browser_navigate",
        target_app="Google Chrome",
        adapter="playwright_chrome_or_cdp",
        executor_target="bridge",
        permissions=("web_access",),
        input_schema={"url": "https:// URL"},
        expected_result="Page loaded and accessible content extracted via Playwright",
        verification_method="dom_title_and_text_non_empty",
        timeout_sec=16.0,
    ),
    # ── File Explorer & Browser Navigation Capabilities ──────────────────────
    CapabilitySpec(
        capability_id="local.open_folder",
        operation="open_folder",
        target_app="File Explorer",
        adapter="win32_explorer_shell",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"folder": "Known folder alias or validated local path"},
        expected_result="Target directory opened in Windows File Explorer",
        verification_method="shell_execute_and_path_exists",
        timeout_sec=8.0,
    ),
    CapabilitySpec(
        capability_id="local.browser.go_back",
        operation="navigate_back",
        target_app="Google Chrome",
        adapter="win32_browser_hotkey_or_history",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"target_app": "Google Chrome | Microsoft Edge | Mozilla Firefox"},
        expected_result="Active browser navigated to previous page",
        verification_method="window_focus_and_input_dispatch",
        timeout_sec=8.0,
    ),
    CapabilitySpec(
        capability_id="local.browser.tab_control",
        operation="tab_control",
        target_app="Google Chrome",
        adapter="win32_browser_hotkey",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"tab_action": "new_tab | close_tab | next_tab | prev_tab | refresh", "target_app": "browser name"},
        expected_result="Requested browser tab shortcut executed on focused browser",
        verification_method="window_focus_and_input_dispatch",
        timeout_sec=8.0,
    ),
    # ── Media Fallback (Explicit YouTube) ─────────────────────────────────────
    CapabilitySpec(
        capability_id="local.youtube.open",
        operation="play_media",
        target_app="YouTube",
        adapter="browser_youtube_url",
        executor_target="desktop_local",
        permissions=("local_actions",),
        input_schema={"url": "https://www.youtube.com/results?search_query=..."},
        expected_result="YouTube search or video opened in browser",
        verification_method="browser_tab_dispatch",
        timeout_sec=10.0,
    ),
)

_APP_SYNONYMS: dict[str, str] = {
    "word": "Microsoft Word",
    "ms word": "Microsoft Word",
    "microsoft word": "Microsoft Word",
    "winword": "Microsoft Word",
    "excel": "Microsoft Excel",
    "ms excel": "Microsoft Excel",
    "microsoft excel": "Microsoft Excel",
    "powerpoint": "Microsoft PowerPoint",
    "ms powerpoint": "Microsoft PowerPoint",
    "microsoft powerpoint": "Microsoft PowerPoint",
    "ppt": "Microsoft PowerPoint",
    "spotify": "Spotify",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "browser": "Google Chrome",
    "edge": "Microsoft Edge",
    "microsoft edge": "Microsoft Edge",
    "msedge": "Microsoft Edge",
    "firefox": "Mozilla Firefox",
    "mozilla firefox": "Mozilla Firefox",
    "explorer": "File Explorer",
    "file explorer": "File Explorer",
    "settings": "Windows Settings",
    "windows settings": "Windows Settings",
    "notepad": "Notepad",
    "discord": "Discord",
    "youtube": "YouTube",
    "yt": "YouTube",
}


def canonical_app_target(name: str | None) -> str:
    clean = " ".join((name or "").strip().split())
    if not clean:
        return ""
    return _APP_SYNONYMS.get(clean.lower(), clean)


class UnifiedCapabilityRegistry:
    """Centralized capability audit, lookup, and deterministic strategy selector."""

    def __init__(self) -> None:
        self._specs: tuple[CapabilitySpec, ...] = _CAPABILITIES

    def list_capabilities(self, target_app: str | None = None) -> list[dict[str, Any]]:
        if not target_app:
            return [s.to_dict() for s in self._specs]
        canon = canonical_app_target(target_app).lower()
        return [
            s.to_dict()
            for s in self._specs
            if s.target_app == "*" or s.target_app.lower() == canon
        ]

    def get(self, capability_id: str) -> CapabilitySpec | None:
        for s in self._specs:
            if s.capability_id == capability_id:
                return s
        return None

    def select_execution_strategy(
        self,
        *,
        operation: str,
        target_app: str,
        registered_protocols: list[str] | None = None,
        installed_apps: list[str] | None = None,
        client_capabilities: list[str] | None = None,
        permissions: dict[str, bool] | None = None,
    ) -> ExecutionStrategyResult:
        """Deterministic execution-path selection following Part 2.3 precedence.

        Never silently substitutes a forbidden fallback (e.g. browser for Spotify).
        """
        canon_app = canonical_app_target(target_app)
        op_low = operation.strip().lower()
        protos = {p.lower().rstrip(":") for p in (registered_protocols or [])}
        caps_set = {c.lower() for c in (client_capabilities or [])}
        has_desktop = True if client_capabilities is None else ("desktop_local" in caps_set)
        perms = permissions or {}

        # 1. Exact app-specific integration / native protocol adapter
        exact = [
            s
            for s in self._specs
            if s.operation == op_low and s.target_app.lower() == canon_app.lower()
        ]
        for spec in exact:
            missing_p = [p for p in spec.permissions if perms.get(p) is False]
            if missing_p:
                return ExecutionStrategyResult(
                    selected=None,
                    precedence_tier="permission_blocked",
                    target_app=canon_app,
                    operation=op_low,
                    available=False,
                    reason="missing_permission",
                    limitation_explanation=f"I need {', '.join(missing_p)} permission enabled first.",
                    missing_permissions=missing_p,
                )
            if spec.executor_target == "desktop_local" and not has_desktop:
                return ExecutionStrategyResult(
                    selected=None,
                    precedence_tier="desktop_unavailable",
                    target_app=canon_app,
                    operation=op_low,
                    available=False,
                    reason="desktop_client_not_connected",
                    limitation_explanation=f"Connect Friday Desktop on Windows so I can control {canon_app}.",
                )
            if spec.requires_protocol and not protos and not installed_apps:
                return ExecutionStrategyResult(
                    selected=None,
                    precedence_tier="app_not_installed",
                    target_app=canon_app,
                    operation=op_low,
                    available=False,
                    reason="target_capability_unverified",
                    limitation_explanation=f"I couldn't verify whether {canon_app} is installed on this PC yet. I won't open a browser automatically.",
                    alternatives=[],
                )
            if spec.requires_protocol and protos and spec.requires_protocol.lower() not in protos:
                # Protocol explicitly reported absent -> check if app is installed before failing
                app_installed = any(
                    canon_app.lower() in a.lower() for a in (installed_apps or [])
                )
                if not app_installed and installed_apps:
                    return ExecutionStrategyResult(
                        selected=None,
                        precedence_tier="app_not_installed",
                        target_app=canon_app,
                        operation=op_low,
                        available=False,
                        reason="target_app_not_installed",
                        limitation_explanation=f"{canon_app} doesn't look installed or accessible on this PC. I won't open a browser automatically.",
                        alternatives=[],
                    )
            tier = (
                "native_protocol_uri"
                if spec.requires_protocol
                else "app_specific_integration"
            )
            return ExecutionStrategyResult(
                selected=spec,
                precedence_tier=tier,
                target_app=canon_app,
                operation=op_low,
                available=True,
                reason=f"Selected {spec.adapter} for {canon_app}",
            )

        # 2. Generic desktop automation adapter (when no forbidden fallback blocks it)
        if op_low in {"write_text", "type_text"} and has_desktop:
            generic = self.get("local.desktop.type_text")
            if generic:
                return ExecutionStrategyResult(
                    selected=generic,
                    precedence_tier="desktop_automation",
                    target_app=canon_app or "Active Window",
                    operation=op_low,
                    available=True,
                    reason=f"Using desktop keyboard automation for {canon_app or 'active window'}",
                )

        if op_low in {"launch_app", "activate_app"} and has_desktop:
            spec = self.get("local.desktop.focus_window" if op_low == "activate_app" else "local.launch_app")
            if spec:
                return ExecutionStrategyResult(
                    selected=spec,
                    precedence_tier="desktop_automation",
                    target_app=canon_app,
                    operation=op_low,
                    available=True,
                    reason=f"Using {spec.adapter}",
                )

        # 3. Transparent limitation (never invented prematurely — only after full registry check)
        return ExecutionStrategyResult(
            selected=None,
            precedence_tier="limitation",
            target_app=canon_app,
            operation=op_low,
            available=False,
            reason="no_verified_adapter",
            limitation_explanation=f"I don't have a verified way to {op_low.replace('_', ' ')} in {canon_app or 'that app'} yet.",
        )


CAPABILITY_REGISTRY = UnifiedCapabilityRegistry()
