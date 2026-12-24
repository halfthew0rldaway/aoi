"""Honest, secret-free readiness & live daemon probe for the MiniSkydive integration."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from ..adapter.client import MiniSkydiveClient
from ..adapter.wakeword import acoustic_wakeword_status
from ..configuration.flags import MiniSkydiveFlags
from ..lifecycle.coordinator import GuiExecutionCoordinator
from ..lifecycle.supervisor import SidecarSupervisor

_OPTIONAL_DEPS = (
    "httpx",
    "numpy",
    "onnxruntime",
    "PIL",
    "pydantic",
    "sherpa_onnx",
    "sounddevice",
    "starlette",
    "uvicorn",
    "websockets",
    "openwakeword",
)


def probe_health(
    flags: MiniSkydiveFlags,
    coordinator: GuiExecutionCoordinator | None = None,
    supervisor: SidecarSupervisor | None = None,
    *,
    check_daemon: bool = False,
) -> dict[str, Any]:
    upstream_meta_path = Path(__file__).resolve().parents[1] / "UPSTREAM.json"
    upstream_info: dict[str, Any] = {}
    if upstream_meta_path.is_file():
        try:
            data = json.loads(upstream_meta_path.read_text(encoding="utf-8"))
            upstream_info = {
                "repo": data.get("upstream_repo"),
                "version": data.get("version"),
                "commit_sha": data.get("commit_sha"),
                "license": data.get("license"),
            }
        except Exception:
            upstream_info = {}

    sup = supervisor or SidecarSupervisor(flags)
    sup_status = sup.status()
    deps = {pkg: bool(importlib.util.find_spec(pkg)) for pkg in _OPTIONAL_DEPS}

    daemon_health: dict[str, Any] | None = None
    if check_daemon and flags.enabled:
        daemon_health = MiniSkydiveClient(flags, coordinator=coordinator).health()

    return {
        "enabled": flags.enabled,
        "active_subsystems": flags.active_subsystems(),
        "loopback_endpoint": flags.base_url,
        "confirm_risky_actions": flags.confirm_risky_actions,
        "dry_run": flags.dry_run,
        "vad_backend": flags.vad_backend,
        "asr_mode": flags.asr_mode,
        "upstream": upstream_info,
        "upstream_present": bool(sup_status.get("upstream_present")),
        "supervisor": sup_status,
        "daemon_health": daemon_health,
        "python_deps": deps,
        "wakeword": acoustic_wakeword_status(),
        "indonesian_asr_in_upstream": False,  # SenseVoice covers zh/en/ja/ko/yue only; use Friday cloud-first STT
        "active_gui_owner": coordinator.active_owner() if coordinator is not None else "none",
        "emergency_stopped": coordinator.is_emergency_stopped() if coordinator is not None and hasattr(coordinator, "is_emergency_stopped") else False,
        "ready_for_daemon": bool(
            sup_status.get("upstream_present")
            and all(deps.get(k) for k in ("httpx", "starlette", "uvicorn", "websockets"))
        ),
        "ready_for_local_sensevoice": bool(deps.get("sherpa_onnx") and deps.get("onnxruntime")),
        "ready_for_local_wakeword_model": bool(deps.get("openwakeword")),
    }
