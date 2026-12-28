"""Hybrid Computer-Use Foundation (UFO² Native Control + MiniSkydive Visual Loop).

Architectural ownership:
- AOI / Friday (`ConversationCoordinator`) remains the SINGLE authoritative owner of
  conversation history, task lifecycle, memory, permissions, and verification.
- Zero duplicate orchestrators, zero duplicate memory databases, zero mandatory cloud vision.
- Reuses existing Rust capabilities (`window_manager.rs`, `desktop_vision.rs`,
  `desktop_automation.rs`) and `desktop_execution.EXECUTION_PRECEDENCE`.
- Provides:
  1. `FrameObservation` + negative-origin/portrait/DPI-safe coordinate transforms.
  2. Freshness & stale-geometry target grounding guard (`validate_action_grounding`).
  3. `InputOwnershipManager`: bounded TTL leases, mutual exclusion, cancellation release,
     and manual user-cursor yield detection.
  4. `requires_sensitive_confirmation`: deterministic safety gate for sensitive actions.
  5. `select_execution_strategy`: System 1 (fast native/UIA/Win32) vs System 2 (visual) routing.
  6. `HybridExecutionController`: closed-loop `Observe -> Ground -> Act -> Observe -> Verify -> Recover`
     that refuses blind retries when post-action state may already have succeeded.
"""

from __future__ import annotations

import math
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable, Literal

from desktop_execution import COMPATIBILITY_MATRIX, EXECUTION_PRECEDENCE

InteractionMode = Literal["observe", "assist", "direct_control"]
ExecutionTier = Literal[
    "native_app_api_or_com",
    "windows_ui_automation",
    "win32_window_management",
    "playwright_browser_dom",
    "visual_fallback_ocr_or_omni",
    "guarded_keyboard_mouse",
]

_SENSITIVE_ACTION_RE = re.compile(
    r"\b("
    r"purchase|buy\s+now|checkout|pay\s+|payment|credit\s+card|bank\s+transfer|wire\s+money|"
    r"send\s+(?:email|message|dm|sms|whatsapp|telegram)|submit\s+password|enter\s+password|"
    r"sign\s+in\s+with|delete\s+(?:permanently|all|account|database|repo)|format\s+drive|"
    r"drop\s+table|rm\s+-rf|uninstall|factory\s+reset|irreversible|uac|administrator\s+prompt"
    r")\b",
    re.IGNORECASE,
)


def _now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class FrameObservation:
    """Lightweight frame metadata linking visual actions to a specific capture generation."""

    frame_id: int
    captured_at_ms: int
    target_kind: str  # "monitor" | "all" | "window"
    target_id: str
    monitor_id: str
    src_x: int
    src_y: int
    src_w: int
    src_h: int
    width: int
    height: int
    scale_factor: float = 1.0
    rect_fingerprint: str = ""
    change_ratio: float = 1.0
    cursor_x: int = 0
    cursor_y: int = 0
    blocked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_desktop_frame_payload(
        cls,
        payload: dict[str, Any],
        *,
        monitor_id: str = "",
        rect_fingerprint: str = "",
        captured_at_ms: int | None = None,
    ) -> "FrameObservation":
        """Build a grounded FrameObservation from Rust `DesktopVisionService::capture_frame` output."""
        return cls(
            frame_id=int(payload.get("frameId") or payload.get("frame_id") or 0),
            captured_at_ms=int(captured_at_ms if captured_at_ms is not None else (payload.get("captured_at_ms") or _now_ms())),
            target_kind=str(payload.get("targetKind") or payload.get("target_kind") or "monitor"),
            target_id=str(payload.get("targetId") or payload.get("target_id") or "primary"),
            monitor_id=str(monitor_id or payload.get("monitorId") or payload.get("monitor_id") or ""),
            src_x=int(payload.get("srcX") if payload.get("srcX") is not None else (payload.get("src_x") or 0)),
            src_y=int(payload.get("srcY") if payload.get("srcY") is not None else (payload.get("src_y") or 0)),
            src_w=int(payload.get("srcW") if payload.get("srcW") is not None else (payload.get("src_w") or 0)),
            src_h=int(payload.get("srcH") if payload.get("srcH") is not None else (payload.get("src_h") or 0)),
            width=int(payload.get("width") or 0),
            height=int(payload.get("height") or 0),
            scale_factor=float(payload.get("scaleFactor") or payload.get("scale_factor") or 1.0),
            rect_fingerprint=str(rect_fingerprint or payload.get("rectFingerprint") or payload.get("rect_fingerprint") or ""),
            change_ratio=float(payload.get("changeRatio") if payload.get("changeRatio") is not None else (payload.get("change_ratio") or 0.0)),
            cursor_x=int(payload.get("cursorX") if payload.get("cursorX") is not None else (payload.get("cursor_x") or 0)),
            cursor_y=int(payload.get("cursorY") if payload.get("cursorY") is not None else (payload.get("cursor_y") or 0)),
            blocked_reason=payload.get("blockedReason") or payload.get("blocked_reason"),
        )


@dataclass(frozen=True)
class GroundedTarget:
    """Result of hybrid UIA -> local RapidOCR control grounding bound to a FrameObservation."""

    ok: bool
    source: Literal["uia", "local_ocr", "none"]
    label: str
    physical_x: int | None
    physical_y: int | None
    confidence: float
    frame_id: int | None
    ambiguous: bool = False
    candidates: list[str] = field(default_factory=list)
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def ground_control_hybrid(
    query: str,
    *,
    obs: FrameObservation | None,
    uia_elements: list[dict[str, Any]] | None = None,
    ocr_boxes: list[dict[str, Any]] | None = None,
) -> GroundedTarget:
    """Resolve a target control via UIA first, then local OCR bounding boxes mapped to desktop coords.

    Redacts password fields automatically and rejects ambiguous multi-matches honestly.
    """
    needle = " ".join((query or "").strip().lower().split())
    frame_id = obs.frame_id if obs is not None else None
    if not needle:
        return GroundedTarget(False, "none", "", None, None, 0.0, frame_id, reason="empty_query")

    # 1. Structured Windows UI Automation first (UFO² precedence)
    uia_hits: list[dict[str, Any]] = []
    for el in uia_elements or []:
        if el.get("isPassword") or el.get("is_password"):
            continue
        name = str(el.get("name") or "").strip()
        aid = str(el.get("automationId") or el.get("automation_id") or "").strip()
        bounds = el.get("bounds")
        if not (isinstance(bounds, (list, tuple)) and len(bounds) == 4 and bounds[2] > 0 and bounds[3] > 0):
            continue
        if aid.lower() == needle or needle in name.lower():
            uia_hits.append({"label": name or aid, "bounds": bounds, "exact": aid.lower() == needle or name.lower() == needle})
    if uia_hits:
        exact = [h for h in uia_hits if h["exact"]]
        chosen = exact if exact else uia_hits
        if len(chosen) > 1:
            return GroundedTarget(
                False, "uia", "", None, None, 0.5, frame_id,
                ambiguous=True,
                candidates=[c["label"] for c in chosen[:5]],
                reason="ambiguous_uia_matches",
            )
        bx, by, bw, bh = chosen[0]["bounds"]
        return GroundedTarget(
            True, "uia", chosen[0]["label"],
            int(bx + bw / 2), int(by + bh / 2), 0.96, frame_id, reason="uia_matched",
        )

    # 2. Local RapidOCR visual grounding fallback (requires a valid observation frame)
    if obs is not None and ocr_boxes:
        ocr_hits: list[dict[str, Any]] = []
        for box in ocr_boxes:
            txt = str(box.get("text") or "").strip()
            center = box.get("norm_center")
            conf = float(box.get("confidence") or 0.0)
            if not txt or not (isinstance(center, (list, tuple)) and len(center) == 2):
                continue
            if needle in txt.lower():
                ocr_hits.append({"label": txt, "center": center, "conf": conf, "exact": txt.lower() == needle})
        if ocr_hits:
            exact = [h for h in ocr_hits if h["exact"]]
            chosen = exact if exact else ocr_hits
            if len(chosen) > 1:
                return GroundedTarget(
                    False, "local_ocr", "", None, None, 0.45, frame_id,
                    ambiguous=True,
                    candidates=[c["label"] for c in chosen[:5]],
                    reason="ambiguous_ocr_matches",
                )
            px, py = preview_norm_to_physical(obs, float(chosen[0]["center"][0]), float(chosen[0]["center"][1]))
            return GroundedTarget(
                True, "local_ocr", chosen[0]["label"],
                px, py, float(chosen[0]["conf"]), frame_id, reason="local_ocr_matched",
            )

    return GroundedTarget(False, "none", "", None, None, 0.0, frame_id, reason="control_not_found")


def is_meaningful_change(change_ratio: float, threshold: float = 0.004) -> bool:
    return float(change_ratio) >= float(threshold)


def preview_norm_to_physical(obs: FrameObservation, norm_x: float, norm_y: float) -> tuple[int, int]:
    """Map normalized `[0..1]` image coordinates into virtual-desktop physical coordinates.

    Matches `desktop_vision.rs::preview_to_desktop_physical`; preserves negative origins,
    portrait dimensions, and arbitrary DPI capture boxes.
    """
    nx = max(0.0, min(1.0, float(norm_x)))
    ny = max(0.0, min(1.0, float(norm_y)))
    px = obs.src_x + round(nx * max(1, obs.src_w - 1))
    py = obs.src_y + round(ny * max(1, obs.src_h - 1))
    return int(px), int(py)


def physical_to_preview_norm(obs: FrameObservation, phys_x: int, phys_y: int) -> tuple[float, float]:
    """Inverse mapping from virtual-desktop physical coordinates to normalized `[0..1]`."""
    nx = (int(phys_x) - obs.src_x) / float(max(1, obs.src_w))
    ny = (int(phys_y) - obs.src_y) / float(max(1, obs.src_h))
    return nx, ny


def validate_action_grounding(
    obs: FrameObservation | None,
    *,
    expected_rect_fingerprint: str | None = None,
    current_monitor_id: str | None = None,
    max_age_ms: int = 2500,
    now_ms: int | None = None,
    require_fingerprint: bool = False,
) -> tuple[bool, str]:
    """Reject stale visual coordinates when frame expired, window moved, or monitor changed."""
    if obs is None:
        return False, "missing_observation"
    if obs.blocked_reason:
        return False, f"observation_blocked:{obs.blocked_reason}"
    if obs.src_w <= 0 or obs.src_h <= 0:
        return False, "invalid_capture_bounds"
    now = now_ms if now_ms is not None else _now_ms()
    age_ms = now - obs.captured_at_ms
    if age_ms > max_age_ms:
        return False, f"stale_frame:{age_ms}ms"
    if require_fingerprint and expected_rect_fingerprint and not obs.rect_fingerprint:
        return False, "missing_window_fingerprint"
    if expected_rect_fingerprint and obs.rect_fingerprint and expected_rect_fingerprint != obs.rect_fingerprint:
        return False, "stale_window_geometry"
    if current_monitor_id and obs.monitor_id and current_monitor_id != obs.monitor_id:
        return False, "monitor_changed"
    return True, "grounded"


def requires_sensitive_confirmation(action_label: str, context_text: str = "") -> tuple[bool, str]:
    """Deterministically require user confirmation before risky or irreversible actions."""
    combined = f"{action_label or ''} {context_text or ''}".strip()
    m = _SENSITIVE_ACTION_RE.search(combined)
    if m:
        return True, f"sensitive_action:{m.group(0).strip().lower()}"
    return False, "safe"


@dataclass
class InputOwnershipLease:
    task_id: str
    device_id: str
    owner_stream: str  # "system1" | "system2" | "hybrid"
    acquired_at_ms: int
    expires_at_ms: int
    last_agent_cursor: tuple[int, int] | None = None
    interrupted: bool = False
    yield_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "device_id": self.device_id,
            "owner_stream": self.owner_stream,
            "acquired_at_ms": self.acquired_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "last_agent_cursor": list(self.last_agent_cursor) if self.last_agent_cursor else None,
            "interrupted": self.interrupted,
            "yield_reason": self.yield_reason,
        }


class InputOwnershipManager:
    """Thread-safe single-owner lease manager for cursor and keyboard input per device."""

    def __init__(self, default_ttl_s: float = 10.0) -> None:
        self.default_ttl_ms = int(max(1.0, float(default_ttl_s)) * 1000)
        self._lock = threading.RLock()
        self._leases: dict[str, InputOwnershipLease] = {}

    def _prune_expired_locked(self, now: int) -> None:
        expired = [dev for dev, lease in self._leases.items() if now >= lease.expires_at_ms or lease.interrupted]
        for dev in expired:
            self._leases.pop(dev, None)

    def acquire(
        self,
        *,
        device_id: str,
        task_id: str,
        owner_stream: str = "hybrid",
        ttl_s: float | None = None,
        now_ms: int | None = None,
    ) -> tuple[bool, InputOwnershipLease | None, str]:
        now = now_ms if now_ms is not None else _now_ms()
        ttl_ms = int(max(1.0, float(ttl_s)) * 1000) if ttl_s is not None else self.default_ttl_ms
        dev = (device_id or "local").strip().lower()
        with self._lock:
            self._prune_expired_locked(now)
            existing = self._leases.get(dev)
            if existing is not None and existing.task_id != task_id:
                return False, existing, f"input_busy:{existing.task_id}"
            lease = InputOwnershipLease(
                task_id=task_id,
                device_id=dev,
                owner_stream=owner_stream,
                acquired_at_ms=existing.acquired_at_ms if existing else now,
                expires_at_ms=now + ttl_ms,
                last_agent_cursor=existing.last_agent_cursor if existing else None,
            )
            self._leases[dev] = lease
            return True, lease, "acquired"

    def record_agent_cursor(self, *, device_id: str, task_id: str, x: int, y: int) -> None:
        dev = (device_id or "local").strip().lower()
        with self._lock:
            lease = self._leases.get(dev)
            if lease is not None and lease.task_id == task_id:
                lease.last_agent_cursor = (int(x), int(y))

    def check_user_yield(
        self,
        *,
        device_id: str,
        task_id: str,
        current_cursor: tuple[int, int],
        tolerance_px: int = 28,
    ) -> tuple[bool, str]:
        """Yield ownership if the user manually moved the cursor away from Friday's last point."""
        dev = (device_id or "local").strip().lower()
        with self._lock:
            lease = self._leases.get(dev)
            if lease is None or lease.task_id != task_id:
                return False, "not_owner"
            if lease.last_agent_cursor is None:
                return False, "no_prior_cursor"
            dx = int(current_cursor[0]) - lease.last_agent_cursor[0]
            dy = int(current_cursor[1]) - lease.last_agent_cursor[1]
            dist = math.hypot(dx, dy)
            if dist > float(tolerance_px):
                lease.interrupted = True
                lease.yield_reason = f"user_cursor_delta:{int(round(dist))}px"
                self._leases.pop(dev, None)
                return True, lease.yield_reason
            return False, "owner_consistent"

    def interrupt(self, *, device_id: str, task_id: str | None = None, reason: str = "interrupted") -> bool:
        dev = (device_id or "local").strip().lower()
        with self._lock:
            lease = self._leases.get(dev)
            if lease is None:
                return False
            if task_id is not None and lease.task_id != task_id:
                return False
            lease.interrupted = True
            lease.yield_reason = reason
            self._leases.pop(dev, None)
            return True

    def interrupt_task(self, *, task_id: str, reason: str = "interrupted") -> int:
        """Release any active lease owned by `task_id` regardless of device key alias."""
        released = 0
        with self._lock:
            for dev, lease in list(self._leases.items()):
                if lease.task_id == task_id:
                    lease.interrupted = True
                    lease.yield_reason = reason
                    self._leases.pop(dev, None)
                    released += 1
        return released

    def release(self, *, device_id: str, task_id: str) -> bool:
        return self.interrupt(device_id=device_id, task_id=task_id, reason="released")

    def status(self, device_id: str = "local", *, now_ms: int | None = None) -> dict[str, Any]:
        now = now_ms if now_ms is not None else _now_ms()
        dev = (device_id or "local").strip().lower()
        with self._lock:
            self._prune_expired_locked(now)
            lease = self._leases.get(dev)
            return {
                "locked": lease is not None,
                "lease": lease.to_dict() if lease else None,
            }


@dataclass(frozen=True)
class HybridStrategy:
    tier: ExecutionTier
    runtime: Literal["system1", "system2"]
    reason: str
    requires_visual_frame: bool
    uses_input_lease: bool


def select_execution_strategy(
    *,
    operation: str,
    native_api_available: bool = False,
    uia_available: bool = False,
    playwright_available: bool = False,
    visual_confidence: float = 0.0,
    ambiguous_layout: bool = False,
) -> HybridStrategy:
    """Select the fastest reliable hybrid tier, escalating to System 2 only when needed."""
    op = (operation or "").strip().lower()
    if op in {"move_window", "maximize", "minimize", "restore", "snap", "list_monitors", "list_windows"}:
        return HybridStrategy("win32_window_management", "system1", "Deterministic Win32 window control.", False, False)
    if native_api_available and not ambiguous_layout:
        return HybridStrategy("native_app_api_or_com", "system1", "Structured native API/COM/GSMTC adapter.", False, False)
    if op.startswith("browser_") and playwright_available and not ambiguous_layout:
        return HybridStrategy("playwright_browser_dom", "system1", "Structured Playwright DOM interaction.", False, False)
    if uia_available and not ambiguous_layout:
        return HybridStrategy("windows_ui_automation", "system1", "In-process COM IUIAutomation control tree.", False, True)
    if ambiguous_layout or visual_confidence < 0.7:
        return HybridStrategy("visual_fallback_ocr_or_omni", "system2", "Ambiguous or inaccessible UI requires grounded visual reasoning.", True, True)
    return HybridStrategy("guarded_keyboard_mouse", "system1", "Grounded SendInput fallback with stale-geometry validation.", True, True)


@dataclass
class ClosedLoopResult:
    ok: bool
    verified: bool
    status: str  # "verified" | "needs_confirmation" | "blocked_mode" | "blocked_ownership" | "stale_target" | "ambiguous_no_retry" | "failed"
    strategy: dict[str, Any]
    attempts: int
    before_frame_id: int | None
    after_frame_id: int | None
    summary: str
    escalated_system2: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class HybridExecutionController:
    """Closed-loop computer-use runner operating underneath ConversationCoordinator.

    Enforces `Observe -> Ground -> Authorize/Own -> Act -> Observe Again -> Verify -> Recover`.
    Zero mandatory cloud vision dependency (`system2_reasoner` is optional and None by default).
    """

    def __init__(
        self,
        *,
        ownership: InputOwnershipManager | None = None,
        system2_reasoner: Callable[[FrameObservation, str], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        self.ownership = ownership or InputOwnershipManager()
        self.system2_reasoner = system2_reasoner
        self._meta_lock = threading.RLock()
        self.capture_mode: InteractionMode = "observe"
        self.latest_observation: FrameObservation | None = None
        self.last_takeover_reason: str = ""
        self.last_takeover_at_ms: int | None = None

    def record_observation(self, obs: FrameObservation, *, mode: InteractionMode | None = None) -> dict[str, Any]:
        """Store latest frame metadata (never raw screenshot pixels) for grounding & Notch/Web status."""
        with self._meta_lock:
            self.latest_observation = obs
            if mode in {"observe", "assist", "direct_control"}:
                self.capture_mode = mode
            return obs.to_dict()

    def record_takeover(self, *, device_id: str, reason: str = "user_takeover") -> bool:
        """Immediately release automated input ownership and record takeover visibility."""
        released = self.ownership.interrupt(device_id=device_id, task_id=None, reason=reason)
        with self._meta_lock:
            self.last_takeover_reason = reason
            self.last_takeover_at_ms = _now_ms()
        return released

    def status_snapshot(self, device_id: str = "local", *, max_age_ms: int = 2500) -> dict[str, Any]:
        now = _now_ms()
        with self._meta_lock:
            obs = self.latest_observation
            age_ms = (now - obs.captured_at_ms) if obs is not None else None
            fresh = bool(obs is not None and not obs.blocked_reason and age_ms is not None and age_ms <= max_age_ms)
            return {
                "mode": self.capture_mode,
                "system2_configured": self.system2_reasoner is not None,
                "observation_fresh": fresh,
                "observation_age_ms": age_ms,
                "latest_observation": obs.to_dict() if obs is not None else None,
                "input_ownership": self.ownership.status(device_id=device_id, now_ms=now),
                "last_takeover_reason": self.last_takeover_reason,
                "last_takeover_at_ms": self.last_takeover_at_ms,
            }

    async def execute_step(
        self,
        *,
        task_id: str,
        device_id: str,
        mode: InteractionMode,
        operation: str,
        action_label: str,
        context_text: str = "",
        observe_fn: Callable[[], Awaitable[FrameObservation]],
        act_fn: Callable[[FrameObservation, HybridStrategy], Awaitable[dict[str, Any]]],
        verify_fn: Callable[[FrameObservation, FrameObservation, dict[str, Any]], Awaitable[tuple[bool, str]]],
        expected_rect_fingerprint: str | None = None,
        current_monitor_id: str | None = None,
        native_api_available: bool = False,
        uia_available: bool = False,
        playwright_available: bool = False,
        visual_confidence: float = 0.9,
        ambiguous_layout: bool = False,
        confirmed_sensitive: bool = False,
        max_age_ms: int = 2500,
    ) -> ClosedLoopResult:
        strategy = select_execution_strategy(
            operation=operation,
            native_api_available=native_api_available,
            uia_available=uia_available,
            playwright_available=playwright_available,
            visual_confidence=visual_confidence,
            ambiguous_layout=ambiguous_layout,
        )
        strat_dict = asdict(strategy)

        # 1. Interaction mode enforcement
        if mode == "observe" and strategy.uses_input_lease:
            return ClosedLoopResult(
                ok=False, verified=False, status="blocked_mode", strategy=strat_dict,
                attempts=0, before_frame_id=None, after_frame_id=None,
                summary="Blocked in Observe mode — switch to Assist or Direct Control to act.",
                error="observe_mode_no_input",
            )

        # 2. Sensitive-action confirmation gate
        sensitive, sens_reason = requires_sensitive_confirmation(action_label, context_text)
        if (sensitive or mode == "assist") and strategy.uses_input_lease and not confirmed_sensitive:
            return ClosedLoopResult(
                ok=False, verified=False, status="needs_confirmation", strategy=strat_dict,
                attempts=0, before_frame_id=None, after_frame_id=None,
                summary=f"Confirmation required before executing: {action_label}.",
                error=sens_reason if sensitive else "assist_mode_confirmation",
            )

        # 3. Initial observation + grounding validation (bounded timeout prevents hung leases)
        import asyncio as _asyncio

        try:
            before = await _asyncio.wait_for(observe_fn(), timeout=10.0)
        except _asyncio.TimeoutError:
            return ClosedLoopResult(
                ok=False, verified=False, status="failed", strategy=strat_dict,
                attempts=0, before_frame_id=None, after_frame_id=None,
                summary="Desktop observation timed out before acting.",
                error="observe_timeout",
            )
        if strategy.requires_visual_frame:
            ok_g, g_reason = validate_action_grounding(
                before,
                expected_rect_fingerprint=expected_rect_fingerprint,
                current_monitor_id=current_monitor_id,
                max_age_ms=max_age_ms,
                require_fingerprint=True,
            )
            if not ok_g:
                return ClosedLoopResult(
                    ok=False, verified=False, status="stale_target", strategy=strat_dict,
                    attempts=0, before_frame_id=before.frame_id, after_frame_id=None,
                    summary="Screen state changed before acting — aborted stale target.",
                    error=g_reason,
                )

        # 4. Acquire central input ownership lease + check user yield
        lease_acquired = False
        if strategy.uses_input_lease:
            ok_lease, _lease, lease_reason = self.ownership.acquire(
                device_id=device_id,
                task_id=task_id,
                owner_stream=strategy.runtime,
            )
            if not ok_lease:
                return ClosedLoopResult(
                    ok=False, verified=False, status="blocked_ownership", strategy=strat_dict,
                    attempts=0, before_frame_id=before.frame_id, after_frame_id=None,
                    summary="Another task currently controls input on this device.",
                    error=lease_reason,
                )
            lease_acquired = True
            yielded, y_reason = self.ownership.check_user_yield(
                device_id=device_id,
                task_id=task_id,
                current_cursor=(before.cursor_x, before.cursor_y),
            )
            if yielded:
                return ClosedLoopResult(
                    ok=False, verified=False, status="blocked_ownership", strategy=strat_dict,
                    attempts=0, before_frame_id=before.frame_id, after_frame_id=None,
                    summary="Paused because you moved the mouse.",
                    error=y_reason,
                )

        escalated = False
        try:
            # 5. Optional System 2 reasoning hook (bounded timeout; never mandatory!)
            if strategy.runtime == "system2" and self.system2_reasoner is not None:
                escalated = True
                _ = await _asyncio.wait_for(self.system2_reasoner(before, action_label), timeout=12.0)

            # Re-validate freshness immediately before acting so async waits never click stale coordinates
            if strategy.requires_visual_frame:
                ok_pre, pre_reason = validate_action_grounding(
                    before,
                    expected_rect_fingerprint=expected_rect_fingerprint,
                    current_monitor_id=current_monitor_id,
                    max_age_ms=max_age_ms,
                    require_fingerprint=True,
                )
                if not ok_pre:
                    return ClosedLoopResult(
                        ok=False, verified=False, status="stale_target", strategy=strat_dict,
                        attempts=0, before_frame_id=before.frame_id, after_frame_id=None,
                        summary="Screen frame expired before input dispatch — aborted stale target.",
                        escalated_system2=escalated,
                        error=pre_reason,
                    )

            # 6. Act -> Observe again -> Verify (all bounded so leases can never leak on hangs)
            act_res = await _asyncio.wait_for(act_fn(before, strategy), timeout=15.0)
            if act_res.get("cursor") and isinstance(act_res["cursor"], (tuple, list)) and len(act_res["cursor"]) == 2:
                self.ownership.record_agent_cursor(
                    device_id=device_id,
                    task_id=task_id,
                    x=int(act_res["cursor"][0]),
                    y=int(act_res["cursor"][1]),
                )
            after = await _asyncio.wait_for(observe_fn(), timeout=10.0)
            verified, v_summary = await _asyncio.wait_for(verify_fn(before, after, act_res), timeout=10.0)
            if verified:
                return ClosedLoopResult(
                    ok=True, verified=True, status="verified", strategy=strat_dict,
                    attempts=1, before_frame_id=before.frame_id, after_frame_id=after.frame_id,
                    summary=v_summary, escalated_system2=escalated,
                )

            # Never blindly repeat an action if the screen materially changed (it may already have succeeded!)
            screen_changed = is_meaningful_change(after.change_ratio) and after.frame_id != before.frame_id
            if screen_changed and not act_res.get("safe_to_retry", False):
                return ClosedLoopResult(
                    ok=False, verified=False, status="ambiguous_no_retry", strategy=strat_dict,
                    attempts=1, before_frame_id=before.frame_id, after_frame_id=after.frame_id,
                    summary=v_summary or "Screen changed after action — stopped instead of repeating blindly.",
                    escalated_system2=escalated,
                    error="ambiguous_post_action_state",
                )

            # One safe recovery attempt on unchanged failure when native fallback was allowed
            if act_res.get("ok") is False and strategy.tier == "native_app_api_or_com" and uia_available:
                fallback = select_execution_strategy(
                    operation=operation, native_api_available=False, uia_available=True
                )
                act2 = await act_fn(after, fallback)
                after2 = await observe_fn()
                v2, s2 = await verify_fn(after, after2, act2)
                return ClosedLoopResult(
                    ok=v2, verified=v2, status="verified" if v2 else "failed",
                    strategy=asdict(fallback), attempts=2,
                    before_frame_id=before.frame_id, after_frame_id=after2.frame_id,
                    summary=s2, escalated_system2=escalated,
                    error=None if v2 else str(act2.get("error") or "recovery_failed"),
                )

            return ClosedLoopResult(
                ok=False, verified=False, status="failed", strategy=strat_dict,
                attempts=1, before_frame_id=before.frame_id, after_frame_id=after.frame_id,
                summary=v_summary, escalated_system2=escalated,
                error=str(act_res.get("error") or "verification_failed"),
            )
        finally:
            if lease_acquired:
                self.ownership.release(device_id=device_id, task_id=task_id)


def get_hybrid_compatibility_report() -> dict[str, Any]:
    return {
        "execution_precedence": list(EXECUTION_PRECEDENCE),
        "components": COMPATIBILITY_MATRIX,
        "authoritative_orchestrator": "bridge.conversation_coordinator.ConversationCoordinator",
        "mandatory_cloud_vision": False,
        "spotify_oauth_required_for_gui": False,
    }
