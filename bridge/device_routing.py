"""Explicit Device Identity, Execution Target Affinity & Cross-Device Isolation.

Core invariant:
    Friday must resolve WHICH machine the user is talking to BEFORE deciding
    WHICH adapter executes an action. A connected device is never automatically
    the correct execution device.

Shared single source of truth used by:
- `bridge/conversation_coordinator.py` (voice/Notch task routing & affinity)
- `bridge/friday_chat.py` (tool selection & system prompt grounding)
- `bridge/friday_tools.py` (runtime cross-device authorization & Fedora guard)
- `bridge/desktop_context.py` (multi-device presence registry)
"""

from __future__ import annotations

import os
import platform
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

OperatingSystem = Literal["windows", "linux", "android", "macos", "unknown"]
ExecutionScope = Literal["local_desktop", "remote_device", "bridge"]

WINDOWS_SURFACES: frozenset[str] = frozenset(
    {"desktop_notch", "friday_notch", "desktop_voice", "desktop_mascot", "friday_desktop"}
)
LINUX_SURFACES: frozenset[str] = frozenset({"pocketdock_desktop", "fedora_agent", "fedora_desktop"})
ANDROID_SURFACES: frozenset[str] = frozenset({"pocketdock_android", "pocketdock"})


def _now_ms() -> int:
    return int(time.time() * 1000)


def normalize_os(raw: str | None) -> OperatingSystem:
    low = (raw or "").strip().lower()
    if not low:
        return "unknown"
    if low in {"win32", "windows", "win", "nt"} or "windows" in low:
        return "windows"
    if low in {"linux", "fedora", "ubuntu", "debian"} or "linux" in low or "fedora" in low:
        return "linux"
    if low in {"android"} or "android" in low:
        return "android"
    if low in {"darwin", "macos", "osx", "mac"}:
        return "macos"
    return "unknown"


def infer_os_from_surface(surface: str | None, explicit_os: str | None = None) -> OperatingSystem:
    """Resolve operating system from explicit metadata first, then client surface.

    Never infers OS from a tool name.
    """
    norm = normalize_os(explicit_os)
    if norm != "unknown":
        return norm
    low = (surface or "").strip().lower()
    if low in WINDOWS_SURFACES:
        return "windows"
    if low in LINUX_SURFACES:
        return "linux"
    if low in ANDROID_SURFACES:
        return "android"
    return "unknown"


def infer_client_type(surface: str | None, explicit_type: str | None = None) -> str:
    clean = (explicit_type or "").strip().lower()
    if clean:
        return clean[:48]
    low = (surface or "").strip().lower()
    if low in {"desktop_notch", "friday_notch", "desktop_voice"}:
        return "friday_notch"
    if low in {"desktop_mascot", "friday_desktop"}:
        return "friday_desktop"
    if low in LINUX_SURFACES:
        return "friday_desktop_agent"
    if low in ANDROID_SURFACES:
        return "pocketdock_android"
    if low in {"web", "aoi_web"}:
        return "aoi_web"
    return low or "unknown"


def normalize_device_id(raw: str | None) -> str:
    clean = " ".join((raw or "").strip().split())
    return clean[:96]


def is_fedora_device_id(device_id: str | None) -> bool:
    low = (device_id or "").strip().lower()
    return low == "fedora" or "fedora" in low


def is_running_on_fedora_host() -> bool:
    """Return True only when this Python process is actually running on a Fedora Linux host."""
    if os.name == "nt":
        return False
    node_low = platform.node().strip().lower()
    if "fedora" in node_low:
        return True
    os_release = Path("/etc/os-release")
    if os_release.is_file():
        try:
            txt = os_release.read_text(encoding="utf-8", errors="ignore").lower()
            if re.search(r"^id\s*=\s*\"?fedora\"?\s*$", txt, re.MULTILINE):
                return True
        except OSError:
            pass
    return False


def display_name_for_device(device_id: str, operating_system: OperatingSystem, client_type: str = "") -> str:
    low = device_id.strip().lower()
    if low == "fedora" or "fedora" in low:
        return "Fedora Laptop"
    if low == "vps":
        return "AOI VPS"
    if low == "infinix-hot-60-pro":
        return "Infinix Phone"
    if operating_system == "windows" or low.startswith("desktop-") or "windows" in low:
        return "Windows Desktop"
    if operating_system == "linux":
        return "Linux Workstation"
    if operating_system == "android":
        return "Android Device"
    if client_type == "aoi_web":
        return "AOI Web"
    return device_id or "Unknown Device"


@dataclass
class DeviceRecord:
    device_id: str
    device_name: str
    operating_system: OperatingSystem = "unknown"
    architecture: str = ""
    hostname: str = ""
    client_type: str = "unknown"
    connection_status: Literal["connected", "stale", "offline"] = "connected"
    available_capabilities: list[str] = field(default_factory=list)
    registered_execution_adapters: list[str] = field(default_factory=list)
    active_session_ids: list[str] = field(default_factory=list)
    last_seen_at_ms: int = field(default_factory=_now_ms)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_client_info(
        cls,
        *,
        device_id: str,
        surface: str,
        device_name: str = "",
        operating_system: str | None = None,
        architecture: str = "",
        hostname: str = "",
        client_type: str = "",
        capabilities: list[str] | None = None,
        adapters: list[str] | None = None,
        session_id: str = "",
        connection_status: Literal["connected", "stale", "offline"] = "connected",
        now_ms: int | None = None,
    ) -> "DeviceRecord":
        os_norm = infer_os_from_surface(surface, operating_system)
        c_type = infer_client_type(surface, client_type)
        clean_id = normalize_device_id(device_id) or (
            "fedora" if os_norm == "linux" else "windows-desktop" if os_norm == "windows" else "unknown-device"
        )
        d_name = (device_name or "").strip()[:64] or display_name_for_device(clean_id, os_norm, c_type)
        caps = [str(c).strip() for c in (capabilities or []) if str(c).strip()][:32]
        if not adapters:
            if os_norm == "windows":
                adapters = ["friday_windows_native", "win32_word_com", "spotify_uri_uia_gsmtc"] if "desktop_local" in caps else []
            elif os_norm == "linux":
                adapters = ["fedora_allowlisted_cli", "openclaw_fedora_rpc"]
            else:
                adapters = []
        return cls(
            device_id=clean_id,
            device_name=d_name,
            operating_system=os_norm,
            architecture=(architecture or "").strip()[:32],
            hostname=(hostname or clean_id).strip()[:64],
            client_type=c_type,
            connection_status=connection_status,
            available_capabilities=caps,
            registered_execution_adapters=list(adapters[:16]),
            active_session_ids=[session_id] if session_id else [],
            last_seen_at_ms=now_ms if now_ms is not None else _now_ms(),
        )


@dataclass
class ExecutionTargetDecision:
    origin_device_id: str
    origin_device_name: str
    origin_os: OperatingSystem
    target_device_id: str
    target_device_name: str
    target_os: OperatingSystem
    execution_scope: ExecutionScope
    selected_adapter: str
    selection_reason: str
    inherited_from_context: bool = False
    explicit_override: bool = False
    target_available: bool = True
    blocked: bool = False
    blocked_reason: str = ""
    alternatives: list[str] = field(default_factory=list)

    def to_audit(
        self,
        *,
        dispatch_status: str = "pending",
        execution_device_confirmed: str = "",
        failure_reason: str = "",
    ) -> dict[str, Any]:
        return {
            "origin_device_id": self.origin_device_id,
            "origin_device_name": self.origin_device_name,
            "origin_os": self.origin_os,
            "target_device_id": self.target_device_id,
            "target_device_name": self.target_device_name,
            "target_os": self.target_os,
            "execution_scope": self.execution_scope,
            "selected_adapter": self.selected_adapter,
            "selection_reason": self.selection_reason,
            "inherited_from_context": self.inherited_from_context,
            "explicit_override": self.explicit_override,
            "target_available": self.target_available,
            "blocked": self.blocked,
            "blocked_reason": self.blocked_reason,
            "dispatch_status": dispatch_status,
            "execution_device_confirmed": execution_device_confirmed,
            "failure_reason": failure_reason,
        }


# ── Explicit Remote Device Override Parsing ──────────────────────────────────

# Ignore quoted literals like `Write "Fedora" in Word`
_QUOTED_SPAN_RE = re.compile(r"""["“'][^"”']{1,400}["”']""")

_EXPLICIT_FEDORA_RE = re.compile(
    r"\b(?:"
    r"(?:on|via|using|from|to|through)\s+(?:my\s+|the\s+)?fedora(?:\s+laptop|\s+workstation|\s+linux|\s+machine)?|"
    r"(?:run|execute|launch|open|do|start|restart|check|lock)\s+(?:this|that|it|the\s+\w+|[\w ._-]{1,30})\s+(?:on|via|using)\s+(?:my\s+|the\s+)?fedora(?:\s+laptop|\s+linux)?|"
    r"switch\s+(?:execution\s+)?to\s+(?:my\s+|the\s+)?fedora(?:\s+laptop)?|"
    r"control\s+fedora"
    r")\b",
    re.IGNORECASE,
)

_EXPLICIT_WINDOWS_RE = re.compile(
    r"\b(?:"
    r"(?:on|via|using|to)\s+(?:my\s+|the\s+)?(?:windows\s+(?:desktop|pc|machine)|main\s+desktop|desktop\s+pc|my\s+pc)|"
    r"switch\s+(?:back\s+)?to\s+(?:my\s+|the\s+)?(?:windows\s+(?:desktop|pc)|main\s+desktop|desktop)|"
    r"back\s+on\s+(?:my\s+|the\s+)?(?:windows\s+(?:desktop|pc)|desktop)"
    r")\b",
    re.IGNORECASE,
)


def parse_explicit_device_override(utterance: str) -> str | None:
    """Return 'fedora', 'windows', or None ONLY for explicit target-device instructions.

    Never triggers on quoted text (e.g. `Write "Fedora" in Word`) or casual mentions.
    """
    stripped = _QUOTED_SPAN_RE.sub(" ", utterance or "")
    if not stripped.strip():
        return None
    if _EXPLICIT_FEDORA_RE.search(stripped):
        return "fedora"
    if _EXPLICIT_WINDOWS_RE.search(stripped):
        return "windows"
    return None


def resolve_execution_target(
    *,
    utterance: str,
    origin_device: DeviceRecord,
    active_workflow_device: DeviceRecord | None = None,
    registered_devices: dict[str, DeviceRecord] | None = None,
    requested_target_device_id: str | None = None,
    requires_desktop: bool = True,
    is_followup_in_workflow: bool = False,
) -> ExecutionTargetDecision:
    """Two-phase device resolution strictly separated from capability selection.

    Precedence:
    1. Explicit device override in request payload or current utterance
       (e.g. 'Run this task on my Fedora laptop').
    2. Inherited workflow device affinity when continuing an active workflow
       without switching target.
    3. Originating device identity (default rule for Notch / desktop interactions).
    4. Never silently substitutes another connected device if target is unavailable.
    """
    registry = registered_devices or {}
    explicit_text_target = parse_explicit_device_override(utterance)
    explicit_id = normalize_device_id(requested_target_device_id)

    target: DeviceRecord | None = None
    selection_reason = "Originating-device affinity"
    inherited = False
    explicit_override = False

    def _find_by_kind(kind: str) -> DeviceRecord | None:
        if kind == "fedora":
            for d in registry.values():
                if is_fedora_device_id(d.device_id) or (d.operating_system == "linux" and d.client_type != "aoi_web"):
                    return d
            return DeviceRecord(
                device_id="fedora",
                device_name="Fedora Laptop",
                operating_system="linux",
                hostname="fedora",
                client_type="friday_desktop_agent",
                connection_status="offline",
                registered_execution_adapters=["openclaw_fedora_rpc"],
            )
        if kind == "windows":
            if origin_device.operating_system == "windows":
                return origin_device
            for d in registry.values():
                if d.operating_system == "windows":
                    return d
            return None
        return None

    if explicit_id and explicit_id.lower() != origin_device.device_id.lower():
        explicit_override = True
        target = registry.get(explicit_id) or (
            _find_by_kind("fedora") if is_fedora_device_id(explicit_id) else None
        )
        if target is None:
            return ExecutionTargetDecision(
                origin_device_id=origin_device.device_id,
                origin_device_name=origin_device.device_name,
                origin_os=origin_device.operating_system,
                target_device_id=explicit_id,
                target_device_name=explicit_id,
                target_os="unknown",
                execution_scope="remote_device",
                selected_adapter="none",
                selection_reason="Explicit device target requested",
                explicit_override=True,
                target_available=False,
                blocked=True,
                blocked_reason=f"Requested device '{explicit_id}' is not registered or online. The task was not redirected to another device.",
                alternatives=[d.device_name for d in registry.values() if d.connection_status == "connected"],
            )
        selection_reason = f"Explicit request targeting {target.device_name}"
    elif explicit_text_target == "fedora":
        explicit_override = True
        target = _find_by_kind("fedora")
        selection_reason = "Explicit user instruction targeting Fedora Laptop"
    elif explicit_text_target == "windows":
        explicit_override = origin_device.operating_system != "windows"
        target = _find_by_kind("windows") or origin_device
        selection_reason = "Explicit user instruction targeting Windows Desktop"
    elif is_followup_in_workflow and active_workflow_device is not None:
        # Keep affinity ONLY when the workflow was not an isolated one-shot override onto another OS
        if active_workflow_device.device_id == origin_device.device_id:
            target = active_workflow_device
            inherited = True
            selection_reason = "Inherited from active conversation workflow"
        else:
            target = origin_device
            selection_reason = "Returned to originating-device affinity"
    else:
        target = origin_device
        selection_reason = "Originating-device affinity"

    assert target is not None
    is_remote = target.device_id.lower() != origin_device.device_id.lower()
    scope: ExecutionScope = (
        "bridge"
        if not requires_desktop
        else "remote_device"
        if is_remote
        else "local_desktop"
    )

    # Check target availability WITHOUT redirecting to another machine!
    if requires_desktop and target.connection_status != "connected":
        alts = [
            d.device_name
            for d in registry.values()
            if d.connection_status == "connected" and d.device_id.lower() != target.device_id.lower()
        ]
        return ExecutionTargetDecision(
            origin_device_id=origin_device.device_id,
            origin_device_name=origin_device.device_name,
            origin_os=origin_device.operating_system,
            target_device_id=target.device_id,
            target_device_name=target.device_name,
            target_os=target.operating_system,
            execution_scope=scope,
            selected_adapter="none",
            selection_reason=selection_reason,
            inherited_from_context=inherited,
            explicit_override=explicit_override,
            target_available=False,
            blocked=True,
            blocked_reason=(
                f"{target.device_name} is currently unavailable. "
                "The task has not been redirected to another device."
            ),
            alternatives=alts,
        )

    adapter = (
        "fedora_allowlisted_cli"
        if target.operating_system == "linux" and is_fedora_device_id(target.device_id) and is_running_on_fedora_host()
        else "openclaw_fedora_rpc"
        if target.operating_system == "linux" and is_fedora_device_id(target.device_id)
        else "friday_windows_native"
        if target.operating_system == "windows" and scope == "local_desktop"
        else "openclaw_windows_rpc"
        if target.operating_system == "windows"
        else "bridge_executor"
    )

    return ExecutionTargetDecision(
        origin_device_id=origin_device.device_id,
        origin_device_name=origin_device.device_name,
        origin_os=origin_device.operating_system,
        target_device_id=target.device_id,
        target_device_name=target.device_name,
        target_os=target.operating_system,
        execution_scope=scope,
        selected_adapter=adapter,
        selection_reason=selection_reason,
        inherited_from_context=inherited,
        explicit_override=explicit_override,
        target_available=True,
        blocked=False,
    )


def authorize_device_tool(
    tool_name: str,
    *,
    origin_device_id: str | None = None,
    origin_os: str | None = None,
    client_surface: str | None = None,
    user_message: str = "",
    target_device_id: str | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Enforce strict cross-device isolation before executing any device-control tool.

    Prevents an LLM from silently dispatching `control_fedora` for a request
    originating from Windows Desktop / Friday Notch unless the user explicitly
    requested Fedora.
    """
    eff_os = infer_os_from_surface(client_surface, origin_os)
    eff_origin = normalize_device_id(origin_device_id) or (
        "windows-desktop" if eff_os == "windows" else "unknown"
    )
    explicit = parse_explicit_device_override(user_message)
    explicit_id = normalize_device_id(target_device_id)

    if tool_name == "control_fedora":
        fedora_requested = (
            explicit == "fedora"
            or is_fedora_device_id(explicit_id)
            or (
                "fedora" in (_QUOTED_SPAN_RE.sub(" ", user_message or "").lower())
                and explicit != "windows"
            )
        )
        if eff_os == "windows" and not fedora_requested:
            meta = {
                "origin_device_id": eff_origin,
                "origin_os": eff_os,
                "target_device_id": "fedora",
                "target_os": "linux",
                "selected_adapter": "control_fedora",
                "blocked": True,
                "error_class": "cross_device_blocked",
            }
            return (
                False,
                (
                    "Blocked cross-device dispatch: this request came from your Windows desktop, "
                    "not Fedora. I did not run control_fedora. Use native Windows controls instead, "
                    "or explicitly ask to run this on your Fedora laptop."
                ),
                meta,
            )
        if explicit == "windows":
            return (
                False,
                "Blocked cross-device dispatch: you explicitly targeted your Windows desktop, not Fedora.",
                {
                    "origin_device_id": eff_origin,
                    "origin_os": eff_os,
                    "target_device_id": "fedora",
                    "blocked": True,
                    "error_class": "cross_device_blocked",
                },
            )

    if tool_name in {"control_desktop_pc", "desktop_action"} and explicit == "fedora":
        return (
            False,
            "Blocked cross-device dispatch: you explicitly targeted your Fedora laptop, not Windows.",
            {
                "origin_device_id": eff_origin,
                "origin_os": eff_os,
                "target_device_id": eff_origin if eff_os == "windows" else "DESKTOP-8M96RAT",
                "blocked": True,
                "error_class": "cross_device_blocked",
            },
        )

    return (
        True,
        "",
        {
            "origin_device_id": eff_origin,
            "origin_os": eff_os,
            "explicit_override": bool(explicit),
        },
    )
