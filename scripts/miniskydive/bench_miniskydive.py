"""Real Windows performance & resource measurement script for Friday x MiniSkydive."""
from __future__ import annotations

import json
import os
import platform
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from integrations.miniskydive.adapter import (
    MiniSkydiveClient,
    PhraseWakeWordAdapter,
    detect_correction,
    match_speculative_command,
)
from integrations.miniskydive.configuration import MiniSkydiveFlags
from integrations.miniskydive.lifecycle import GuiExecutionCoordinator, SidecarSupervisor


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _pid_ram_mb(pid: int) -> float | None:
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).WorkingSet64 / 1MB"],
            text=True,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
        ).strip()
        return round(float(out), 1)
    except Exception:
        return None


def main() -> None:
    results: dict[str, object] = {
        "machine": platform.node(),
        "os": platform.platform(),
        "python": sys.version.split()[0],
    }

    # 1. Pure in-process adapter latencies (1000 iterations)
    t0 = time.perf_counter()
    for _ in range(1000):
        match_speculative_command("Friday, open Chrome")
    results["intent_match_avg_ms"] = round((time.perf_counter() - t0), 4)

    t0 = time.perf_counter()
    for _ in range(1000):
        detect_correction("Wait, not Chrome. Open VS Code.")
    results["correction_parse_avg_ms"] = round((time.perf_counter() - t0), 4)

    ww = PhraseWakeWordAdapter(enabled=True, mic_enabled=True, cooldown_ms=500)
    t0 = time.perf_counter()
    for i in range(1000):
        ww.evaluate_text_hint("Hey Friday, open Chrome", now_ms=i * 1000)
    results["wakeword_text_gate_avg_ms"] = round((time.perf_counter() - t0), 4)

    coord = GuiExecutionCoordinator()
    t0 = time.perf_counter()
    for i in range(200):
        coord.acquire("miniskydive", f"t_{i}", "reversible_local")
        coord.emergency_stop()
        coord.reset_emergency_stop()
    results["emergency_stop_avg_ms"] = round(((time.perf_counter() - t0) * 1000.0) / 200.0, 4)

    # 2. Real upstream sidecar startup, loopback latency, RAM, and shutdown
    port = _free_port()
    with tempfile.TemporaryDirectory(prefix="ms_bench_") as tmpdir:
        flags = MiniSkydiveFlags(
            enabled=True,
            computer_use_enabled=True,
            host="127.0.0.1",
            port=port,
            dry_run=True,
            vad_backend="energy",
            asr_mode="mock",
            runtime_dir=tmpdir,
        )
        sup = SidecarSupervisor(flags)
        client = MiniSkydiveClient(flags, coordinator=coord)
        t_start = time.perf_counter()
        ok, reason = sup.start(wait_ready_s=15.0)
        results["sidecar_startup_ok"] = ok
        results["sidecar_startup_reason"] = reason
        results["sidecar_startup_ms"] = round((time.perf_counter() - t_start) * 1000.0, 1)
        if ok:
            pid = sup.status()["pid"]
            results["sidecar_pid"] = pid
            results["sidecar_idle_ram_mb"] = _pid_ram_mb(int(pid)) if isinstance(pid, int) else None
            lats: list[float] = []
            for _ in range(10):
                th = time.perf_counter()
                client.health()
                lats.append((time.perf_counter() - th) * 1000.0)
            results["health_rtt_avg_ms"] = round(sum(lats) / len(lats), 2)
            results["health_rtt_max_ms"] = round(max(lats), 2)
            ts = time.perf_counter()
            client.stop()
            results["barge_in_stop_rtt_ms"] = round((time.perf_counter() - ts) * 1000.0, 2)
            t_down = time.perf_counter()
            sup.stop()
            results["shutdown_ms"] = round((time.perf_counter() - t_down) * 1000.0, 1)

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
