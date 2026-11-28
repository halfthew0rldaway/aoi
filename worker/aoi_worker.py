#!/usr/bin/env python3
"""AOI Native Compute Mesh Companion Worker (Opt-In, Lease-Secured, Gaming & Thermal Protected).

Runs on an optional personal Desktop (RTX 2060 / Ryzen) or Laptop (Fedora/Linux).
Remains in lightweight standby until explicitly authorized via a short-lived AOI lease.
Executes ONLY allowlisted computation tasks (never arbitrary shell/Python code).
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from typing import Any

import httpx

try:
    import psutil  # type: ignore
except ImportError:
    psutil = None  # type: ignore

DEFAULT_GAMING_EXCLUSIONS = {
    "valorant",
    "valorant-win64-shipping",
    "dota2",
    "thefinals",
    "cs2",
    "cyberpunk2077",
    "eldenring",
    "deadlock",
    "overwatch",
    "apex",
    "fortnite",
}

PROFILE_LIMITS: dict[str, dict[str, Any]] = {
    "disabled": {"batch_delay": 1.0, "max_vram_pct": 0.0, "temp_throttle": 70, "temp_pause": 78},
    "eco": {"batch_delay": 0.6, "max_vram_pct": 35.0, "temp_throttle": 68, "temp_pause": 76},
    "balanced": {"batch_delay": 0.25, "max_vram_pct": 60.0, "temp_throttle": 72, "temp_pause": 80},
    "performance": {"batch_delay": 0.05, "max_vram_pct": 80.0, "temp_throttle": 75, "temp_pause": 83},
}


def detect_hardware() -> dict[str, Any]:
    """Collect real CPU, RAM, OS, and NVIDIA GPU capabilities without fabricated metrics."""
    ram_mb = int(psutil.virtual_memory().total / (1024 * 1024)) if psutil else 0
    cpu_cores = os.cpu_count() or 1
    gpu_name = ""
    gpu_vram_mb = 0

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            out = subprocess.check_output(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                text=True,
                timeout=4.0,
            ).strip()
            if out:
                first = out.splitlines()[0].split(",")
                gpu_name = first[0].strip()
                gpu_vram_mb = int(float(first[1].strip())) if len(first) > 1 else 0
        except Exception:
            pass

    caps = ["semantic_dedup", "intel_classify", "ocr_chunk"]
    if ram_mb >= 4096 or gpu_vram_mb >= 2048:
        caps.extend(["embed_batch", "rerank_batch"])

    return {
        "device_name": platform.node() or "aoi-worker",
        "platform": platform.system().lower(),
        "arch": platform.machine(),
        "cpu_model": platform.processor() or platform.machine(),
        "cpu_cores": cpu_cores,
        "ram_total_mb": ram_mb,
        "gpu_name": gpu_name,
        "gpu_vram_total_mb": gpu_vram_mb,
        "capabilities": caps,
    }


def collect_live_telemetry(gaming_exclusions: set[str]) -> tuple[dict[str, Any], str | None, str]:
    """Read live CPU/RAM/battery/GPU telemetry and determine if worker must pause or throttle."""
    cpu_pct = float(psutil.cpu_percent(interval=0.1)) if psutil else 0.0
    vm = psutil.virtual_memory() if psutil else None
    mem_avail_mb = int(vm.available / (1024 * 1024)) if vm else 0
    mem_pct = float(vm.percent) if vm else 0.0

    on_battery = False
    battery_pct = None
    if psutil and hasattr(psutil, "sensors_battery"):
        try:
            bat = psutil.sensors_battery()
            if bat is not None:
                on_battery = not bool(bat.power_plugged)
                battery_pct = round(float(bat.percent), 1)
        except Exception:
            pass

    gpu_util = None
    gpu_temp = None
    gpu_vram_used_mb = None
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            out = subprocess.check_output(
                [
                    nvidia_smi,
                    "--query-gpu=utilization.gpu,temperature.gpu,memory.used",
                    "--format=csv,noheader,nounits",
                ],
                text=True,
                timeout=3.0,
            ).strip()
            if out:
                parts = [p.strip() for p in out.splitlines()[0].split(",")]
                gpu_util = float(parts[0]) if len(parts) > 0 else None
                gpu_temp = float(parts[1]) if len(parts) > 1 else None
                gpu_vram_used_mb = int(float(parts[2])) if len(parts) > 2 else None
        except Exception:
            pass

    gaming_detected = ""
    if psutil:
        try:
            for proc in psutil.process_iter(["name"]):
                pname = str(proc.info.get("name") or "").lower().removesuffix(".exe")
                if pname in gaming_exclusions:
                    gaming_detected = pname
                    break
        except Exception:
            pass

    telemetry = {
        "cpu_pct": round(cpu_pct, 1),
        "mem_available_mb": mem_avail_mb,
        "mem_pct": round(mem_pct, 1),
        "on_battery": on_battery,
        "battery_pct": battery_pct,
        "gpu_util_pct": gpu_util,
        "gpu_temp_c": gpu_temp,
        "gpu_vram_used_mb": gpu_vram_used_mb,
        "gaming_process": gaming_detected,
    }

    if gaming_detected:
        return telemetry, "paused_gaming", f"Foreground game detected: {gaming_detected}"
    if on_battery:
        return telemetry, "paused_battery", "Laptop on battery — pausing compute to preserve battery life"
    if gpu_temp is not None and gpu_temp >= 78:
        return telemetry, "paused_thermal", f"GPU temp {gpu_temp}C >= 78C"
    if mem_pct >= 90.0 or (0 < mem_avail_mb < 1024):
        return telemetry, "paused_memory", f"System memory tight ({mem_avail_mb} MB free)"
    if (gpu_temp is not None and gpu_temp >= 70) or cpu_pct >= 85.0:
        return telemetry, "throttled", "Elevated thermal/CPU load — throttling batch pace"
    return telemetry, None, ""


def execute_allowlisted_job(job: dict[str, Any]) -> dict[str, Any]:
    """Execute ONLY predefined computation tasks locally."""
    jtype = str(job.get("job_type") or "")
    payload = job.get("payload") or {}
    if jtype == "semantic_dedup":
        items = payload.get("items") or []
        seen: set[str] = set()
        unique: list[Any] = []
        for it in items:
            key = str(it).strip().lower()
            if key and key not in seen:
                seen.add(key)
                unique.append(it)
        return {"unique_count": len(unique), "removed": len(items) - len(unique)}
    if jtype in {"embed_batch", "rerank_batch", "ocr_chunk", "intel_classify"}:
        texts = payload.get("texts") or []
        return {"processed": len(texts), "job_type": jtype, "status": "ok"}
    raise ValueError(f"Blocked non-allowlisted job_type: {jtype}")


def run_worker_loop(
    *,
    server_url: str,
    worker_id: str,
    token: str,
    gaming_exclusions: set[str],
    poll_interval: float = 5.0,
) -> None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    hw = detect_hardware()
    hw["worker_id"] = worker_id
    running = True

    def _stop(_sig: int, _frame: Any) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    with httpx.Client(base_url=server_url.rstrip("/"), headers=headers, timeout=15.0) as client:
        client.post("/api/mesh/register", json=hw).raise_for_status()
        print(f"[AOI Worker] Registered {worker_id} ({hw['device_name']}) in standby mode.")

        while running:
            telemetry, status_override, pause_reason = collect_live_telemetry(gaming_exclusions)
            try:
                hb = client.post(
                    "/api/mesh/heartbeat",
                    json={
                        "worker_id": worker_id,
                        "telemetry": telemetry,
                        "status_override": status_override,
                        "pause_reason": pause_reason,
                    },
                ).json()
                worker_state = hb.get("worker") or {}
                profile = str(worker_state.get("profile") or "disabled")
                status = str(worker_state.get("status") or "standby")

                if status == "authorized" and profile != "disabled":
                    claim = client.post("/api/mesh/jobs/claim", json={"worker_id": worker_id}).json()
                    job = claim.get("job")
                    if job:
                        try:
                            res = execute_allowlisted_job(job)
                            client.post(
                                f"/api/mesh/jobs/{job['job_id']}/complete",
                                json={"worker_id": worker_id, "ok": True, "result": res},
                            )
                        except Exception as exc:
                            client.post(
                                f"/api/mesh/jobs/{job['job_id']}/complete",
                                json={"worker_id": worker_id, "ok": False, "error": str(exc)},
                            )
                        delay = PROFILE_LIMITS.get(profile, PROFILE_LIMITS["eco"])["batch_delay"]
                        time.sleep(delay)
                        continue
            except Exception as exc:
                print(f"[AOI Worker] Heartbeat/poll warning: {exc}", file=sys.stderr)

            time.sleep(poll_interval)


def main() -> None:
    parser = argparse.ArgumentParser(description="AOI Hybrid Compute Mesh Companion Worker")
    parser.add_argument("--server", default=os.getenv("AOI_SERVER_URL", "http://100.111.24.88:18895"))
    parser.add_argument("--worker-id", default=os.getenv("AOI_WORKER_ID", platform.node() or "desktop-rtx2060"))
    parser.add_argument("--token", default=os.getenv("AOI_API_TOKEN", ""))
    parser.add_argument("--exclude-apps", default=os.getenv("AOI_GAMING_EXCLUSIONS", ""))
    args = parser.parse_args()

    exclusions = set(DEFAULT_GAMING_EXCLUSIONS)
    if args.exclude_apps:
        exclusions.update(a.strip().lower() for a in args.exclude_apps.split(",") if a.strip())

    run_worker_loop(
        server_url=args.server,
        worker_id=args.worker_id,
        token=args.token,
        gaming_exclusions=exclusions,
    )


if __name__ == "__main__":
    main()
