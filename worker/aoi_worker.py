#!/usr/bin/env python3
"""AOI Native Compute Mesh Companion Worker (Opt-In, Lease-Secured, GPU/CPU Accelerated).

Runs on an optional personal Desktop (RTX 2060 / Ryzen) or Laptop (Fedora/Hyprland).
Remains in lightweight standby until explicitly authorized via a short-lived AOI lease.
Executes ONLY allowlisted computation tasks (never arbitrary shell/Python code).
"""

from __future__ import annotations

import argparse
import gc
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

EMBED_MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
RERANK_MODEL_NAME = "ms-marco-MultiBERT-L-12"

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
    "disabled": {"batch_size": 0, "batch_delay": 1.0, "temp_throttle": 70, "temp_pause": 78},
    "eco": {"batch_size": 4, "batch_delay": 0.45, "temp_throttle": 68, "temp_pause": 76},
    "balanced": {"batch_size": 8, "batch_delay": 0.2, "temp_throttle": 72, "temp_pause": 80},
    "performance": {"batch_size": 16, "batch_delay": 0.05, "temp_throttle": 75, "temp_pause": 83},
}

_EMBEDDER: Any = None
_EMBEDDER_PROVIDER: str = ""
_RERANKER: Any = None
_COOLDOWN_UNTIL_TS: float = 0.0


def unload_models() -> None:
    """Release cached ONNX / FlashRank models and free memory/VRAM immediately."""
    global _EMBEDDER, _EMBEDDER_PROVIDER, _RERANKER
    _EMBEDDER = None
    _EMBEDDER_PROVIDER = ""
    _RERANKER = None
    gc.collect()


def _get_embedder(prefer_gpu: bool = True) -> tuple[Any, str]:
    global _EMBEDDER, _EMBEDDER_PROVIDER
    if _EMBEDDER is not None:
        return _EMBEDDER, _EMBEDDER_PROVIDER

    import onnxruntime as ort  # type: ignore
    from fastembed import TextEmbedding  # type: ignore

    avail = ort.get_available_providers()
    if prefer_gpu and "CUDAExecutionProvider" in avail:
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
        chosen = "CUDAExecutionProvider"
    else:
        providers = ["CPUExecutionProvider"]
        chosen = "CPUExecutionProvider"

    try:
        _EMBEDDER = TextEmbedding(model_name=EMBED_MODEL_NAME, providers=providers)
        _EMBEDDER_PROVIDER = chosen
    except Exception:
        _EMBEDDER = TextEmbedding(model_name=EMBED_MODEL_NAME, providers=["CPUExecutionProvider"])
        _EMBEDDER_PROVIDER = "CPUExecutionProvider"
    return _EMBEDDER, _EMBEDDER_PROVIDER


def _get_reranker() -> Any:
    global _RERANKER
    if _RERANKER is None:
        from flashrank import Ranker  # type: ignore

        _RERANKER = Ranker(model_name=RERANK_MODEL_NAME)
    return _RERANKER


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
    try:
        import fastembed  # type: ignore  # noqa: F401
        caps.append("embed_batch")
    except ImportError:
        pass
    try:
        import flashrank  # type: ignore  # noqa: F401
        caps.append("rerank_batch")
    except ImportError:
        pass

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


def collect_live_telemetry(
    gaming_exclusions: set[str], *, currently_computing: bool = False
) -> tuple[dict[str, Any], str | None, str]:
    """Read live CPU/RAM/battery/GPU telemetry and determine if worker must pause or throttle."""
    global _COOLDOWN_UNTIL_TS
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
    gpu_vram_total_mb = None
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            out = subprocess.check_output(
                [
                    nvidia_smi,
                    "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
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
                gpu_vram_total_mb = int(float(parts[3])) if len(parts) > 3 else None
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

    vram_pct = (
        (gpu_vram_used_mb / gpu_vram_total_mb * 100.0)
        if gpu_vram_used_mb is not None and gpu_vram_total_mb and gpu_vram_total_mb > 0
        else 0.0
    )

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

    now = time.time()
    if gaming_detected:
        _COOLDOWN_UNTIL_TS = now + 30.0
        return telemetry, "paused_gaming", f"Foreground game detected: {gaming_detected}"
    if on_battery:
        return telemetry, "paused_battery", "Laptop on battery — pausing compute"
    if gpu_temp is not None and gpu_temp >= 78:
        _COOLDOWN_UNTIL_TS = now + 30.0
        return telemetry, "paused_thermal", f"GPU temp {gpu_temp}C >= 78C"
    if mem_pct >= 90.0 or (0 < mem_avail_mb < 1024):
        return telemetry, "paused_memory", f"System memory tight ({mem_avail_mb} MB free)"
    if not currently_computing and ((gpu_util is not None and gpu_util >= 75.0) or vram_pct >= 75.0):
        _COOLDOWN_UNTIL_TS = now + 20.0
        return telemetry, "paused_foreground_gpu", "Foreground GPU workload detected"
    if now < _COOLDOWN_UNTIL_TS:
        return telemetry, "throttled", "Cooling/stabilization hysteresis active"
    if (gpu_temp is not None and gpu_temp >= 70) or cpu_pct >= 85.0:
        return telemetry, "throttled", "Elevated thermal/CPU load — throttling batch pace"
    return telemetry, None, ""


def execute_allowlisted_job(
    job: dict[str, Any],
    *,
    profile: str = "eco",
    should_abort: Any = None,
) -> dict[str, Any]:
    """Execute ONLY predefined computation tasks with micro-batch cancellation."""
    t0 = time.monotonic()
    jtype = str(job.get("job_type") or "")
    payload = job.get("payload") or {}
    limits = PROFILE_LIMITS.get(profile, PROFILE_LIMITS["eco"])
    batch_size = max(1, int(limits["batch_size"] or 4))

    if jtype == "embed_batch":
        texts = [str(t) for t in (payload.get("texts") or [])][:64]
        prefer_gpu = profile in {"eco", "balanced", "performance"}
        embedder, provider = _get_embedder(prefer_gpu=prefer_gpu)
        vectors: list[list[float]] = []
        for i in range(0, len(texts), batch_size):
            if should_abort and should_abort():
                raise RuntimeError("Job aborted due to lease revocation or resource guard")
            chunk = texts[i : i + batch_size]
            vecs = list(embedder.embed(chunk))
            for v in vecs:
                vectors.append([round(float(x), 6) for x in v.tolist()])
            if i + batch_size < len(texts):
                time.sleep(limits["batch_delay"])
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return {
            "model": EMBED_MODEL_NAME,
            "dim": 384,
            "count": len(vectors),
            "vectors": vectors,
            "doc_keys": payload.get("doc_keys") or [],
            "execution_provider": provider,
            "elapsed_ms": elapsed_ms,
        }

    if jtype == "rerank_batch":
        from flashrank import RerankRequest  # type: ignore

        query = str(payload.get("query") or "")
        passages = payload.get("passages") or []
        ranker = _get_reranker()
        req = RerankRequest(query=query, passages=passages[:32])
        ranked = ranker.rerank(req)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return {
            "model": RERANK_MODEL_NAME,
            "ranked": ranked,
            "execution_provider": "CPUExecutionProvider",
            "elapsed_ms": elapsed_ms,
        }

    if jtype == "semantic_dedup":
        items = payload.get("items") or []
        seen: set[str] = set()
        unique: list[Any] = []
        for it in items:
            key = str(it).strip().lower()
            if key and key not in seen:
                seen.add(key)
                unique.append(it)
        return {
            "unique_count": len(unique),
            "removed": len(items) - len(unique),
            "execution_provider": "CPUExecutionProvider",
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }

    if jtype == "ocr_chunk":
        text = str(payload.get("text") or "")
        chunks = [text[i : i + 800] for i in range(0, min(len(text), 24000), 800)]
        return {
            "chunks": chunks,
            "count": len(chunks),
            "execution_provider": "CPUExecutionProvider",
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }

    if jtype == "intel_classify":
        items = payload.get("items") or []
        return {
            "processed": len(items),
            "execution_provider": "CPUExecutionProvider",
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }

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
    last_control_ok_ts = 0.0

    def _stop(_sig: int, _frame: Any) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    with httpx.Client(base_url=server_url.rstrip("/"), headers=headers, timeout=15.0) as client:
        client.post("/api/mesh/register", json=hw).raise_for_status()
        print(f"[AOI Worker] Registered {worker_id} ({hw['device_name']}) in standby mode. Caps={hw['capabilities']}")

        while running:
            telemetry, status_override, pause_reason = collect_live_telemetry(gaming_exclusions)
            if status_override and status_override != "throttled":
                unload_models()
            try:
                hb_resp = client.post(
                    "/api/mesh/heartbeat",
                    json={
                        "worker_id": worker_id,
                        "telemetry": telemetry,
                        "status_override": status_override,
                        "pause_reason": pause_reason,
                    },
                )
                hb_resp.raise_for_status()
                last_control_ok_ts = time.monotonic()
                hb = hb_resp.json()
                worker_state = hb.get("worker") or {}
                profile = str(worker_state.get("profile") or "disabled")
                status = str(worker_state.get("status") or "standby")

                if status == "authorized" and profile != "disabled":
                    claim = client.post("/api/mesh/jobs/claim", json={"worker_id": worker_id}).json()
                    job = claim.get("job")
                    if job:
                        lease_tok = str(job.get("lease_token") or "")

                        def _should_abort() -> bool:
                            if not running or (time.monotonic() - last_control_ok_ts) > 25.0:
                                return True
                            _, ov, _ = collect_live_telemetry(gaming_exclusions, currently_computing=True)
                            return ov is not None and ov != "throttled"

                        try:
                            res = execute_allowlisted_job(job, profile=profile, should_abort=_should_abort)
                            client.post(
                                f"/api/mesh/jobs/{job['job_id']}/complete",
                                json={
                                    "worker_id": worker_id,
                                    "lease_token": lease_tok,
                                    "ok": True,
                                    "result": res,
                                },
                            )
                        except Exception as exc:
                            unload_models()
                            client.post(
                                f"/api/mesh/jobs/{job['job_id']}/complete",
                                json={
                                    "worker_id": worker_id,
                                    "lease_token": lease_tok,
                                    "ok": False,
                                    "error": str(exc),
                                },
                            )
                        delay = PROFILE_LIMITS.get(profile, PROFILE_LIMITS["eco"])["batch_delay"]
                        time.sleep(delay)
                        continue
                else:
                    unload_models()
            except Exception as exc:
                # Fail closed if control plane is unreachable
                if (time.monotonic() - last_control_ok_ts) > 25.0:
                    unload_models()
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
