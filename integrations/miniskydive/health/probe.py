"""Honest, secret-free readiness probe for the MiniSkydive integration."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from ..configuration.flags import MiniSkydiveFlags
from ..lifecycle.coordinator import GuiExecutionCoordinator

_OPTIONAL_DEPS = ("httpx", "numpy", "onnxruntime", "PIL", "pydantic", "sherpa_onnx", "sounddevice", "starlette", "uvicorn", "websockets", "openwakeword")


def probe_health(
    flags: MiniSkydiveFlags,
    coordinator: GuiExecutionCoordinator | None = None,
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

    deps = {pkg: bool(importlib.util.find_spec(pkg)) for pkg in _OPTIONAL_DEPS}
    return {
        "enabled": flags.enabled,
        "active_subsystems": flags.active_subsystems(),
        "loopback_endpoint": flags.base_url,
        "confirm_risky_actions": flags.confirm_risky_actions,
        "upstream": upstream_info,
        "python_deps": deps,
        "active_gui_owner": coordinator.active_owner() if coordinator is not None else "none",
        "ready_for_daemon": all(deps.get(k) for k in ("httpx", "starlette", "uvicorn", "websockets")),
        "ready_for_local_sensevoice": bool(deps.get("sherpa_onnx") and deps.get("onnxruntime")),
        "ready_for_local_wakeword_model": bool(deps.get("openwakeword")),
    }
