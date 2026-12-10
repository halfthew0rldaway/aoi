from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import shutil
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from friday_chat import _strip_emojis, resolve_provider_config

WIB = timezone(timedelta(hours=7))
GLASS_MUTLAK_URL = "https://fedora.taila787fd.ts.net:8443/#t=500b09d3d26bcf45c09750c823aaecef"


def _is_test_or_disabled() -> bool:
    return bool(
        os.getenv("PYTEST_CURRENT_TEST")
        or os.getenv("FRIDAY_DISABLE_LIVE_PROBES") == "1"
    )


def _now_wib_label() -> str:
    return datetime.now(WIB).strftime("%H:%M:%S")


def _now_wib_iso() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")


def _parse_int_metric(raw: Any) -> int:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    return int(digits) if digits else 0


def collect_host_metrics() -> dict[str, Any]:
    """Read real local host CPU load, memory, swap, root disk, and uptime from Linux /proc & OS."""
    cpu_count = os.cpu_count() or 1
    try:
        load_1m, load_5m, load_15m = os.getloadavg()
    except OSError:
        load_1m = load_5m = load_15m = 0.0

    cpu_load_pct = min(100.0, round((load_1m / max(1, cpu_count)) * 100.0, 1))

    mem_total_kb = 0
    mem_avail_kb = 0
    swap_total_kb = 0
    swap_free_kb = 0
    meminfo_path = Path("/proc/meminfo")
    if meminfo_path.is_file():
        try:
            for line in meminfo_path.read_text(encoding="utf-8").splitlines():
                parts = line.split(":")
                if len(parts) < 2:
                    continue
                key = parts[0].strip()
                val = _parse_int_metric(parts[1])
                if key == "MemTotal":
                    mem_total_kb = val
                elif key == "MemAvailable":
                    mem_avail_kb = val
                elif key == "SwapTotal":
                    swap_total_kb = val
                elif key == "SwapFree":
                    swap_free_kb = val
        except OSError:
            pass

    mem_total_mb = round(mem_total_kb / 1024)
    mem_avail_mb = round(mem_avail_kb / 1024)
    mem_used_mb = max(0, mem_total_mb - mem_avail_mb)
    mem_pct = round((mem_used_mb / mem_total_mb) * 100.0, 1) if mem_total_mb > 0 else 0.0

    swap_total_mb = round(swap_total_kb / 1024)
    swap_used_mb = max(0, swap_total_mb - round(swap_free_kb / 1024))
    swap_pct = round((swap_used_mb / swap_total_mb) * 100.0, 1) if swap_total_mb > 0 else 0.0

    disk_total_gb = 0.0
    disk_used_gb = 0.0
    disk_free_gb = 0.0
    disk_pct = 0.0
    try:
        du = shutil.disk_usage("/")
        disk_total_gb = round(du.total / (1024**3), 1)
        disk_used_gb = round(du.used / (1024**3), 1)
        disk_free_gb = round(du.free / (1024**3), 1)
        disk_pct = round((du.used / du.total) * 100.0, 1) if du.total > 0 else 0.0
    except OSError:
        pass

    uptime_seconds = 0
    uptime_path = Path("/proc/uptime")
    if uptime_path.is_file():
        try:
            raw_up = uptime_path.read_text(encoding="utf-8").strip().split()[0]
            uptime_seconds = int(float(raw_up))
        except (OSError, IndexError, ValueError):
            pass

    return {
        "cpu_count": cpu_count,
        "load_1m": round(load_1m, 2),
        "load_5m": round(load_5m, 2),
        "load_15m": round(load_15m, 2),
        "cpu_load_pct": cpu_load_pct,
        "mem_used_mb": mem_used_mb,
        "mem_total_mb": mem_total_mb,
        "mem_available_mb": mem_avail_mb,
        "mem_pct": mem_pct,
        "swap_used_mb": swap_used_mb,
        "swap_total_mb": swap_total_mb,
        "swap_pct": swap_pct,
        "disk_used_gb": disk_used_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_pct": disk_pct,
        "uptime_seconds": uptime_seconds,
    }


async def _tcp_rtt_ms(host: str, port: int, timeout: float = 1.2) -> int | None:
    t0 = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
        return max(1, int((time.monotonic() - t0) * 1000))
    except Exception:
        return None


async def probe_tailscale_nodes(base_nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enrich static node catalog with real live Tailscale status and TCP RTT when available."""
    nodes = copy.deepcopy(base_nodes)
    if _is_test_or_disabled():
        return nodes

    ts_bin = shutil.which("tailscale")
    if not ts_bin:
        return nodes

    try:
        proc = await asyncio.create_subprocess_exec(
            ts_bin,
            "status",
            "--json",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
        if proc.returncode != 0 or not stdout_b:
            return nodes
        data = json.loads(stdout_b.decode("utf-8", errors="replace"))
    except (OSError, asyncio.TimeoutError, json.JSONDecodeError):
        return nodes

    by_ip: dict[str, dict[str, Any]] = {}
    by_host: dict[str, dict[str, Any]] = {}

    self_info = data.get("Self")
    if isinstance(self_info, dict):
        ips = self_info.get("TailscaleIPs") or []
        ip = str(ips[0]) if ips else ""
        host = str(self_info.get("HostName") or "")
        entry = {
            "hostname": host,
            "ip": ip,
            "os": str(self_info.get("OS") or "linux").lower(),
            "online": bool(self_info.get("Online", True)),
            "last_seen": _now_wib_iso(),
            "is_self": True,
        }
        if ip:
            by_ip[ip] = entry
        if host:
            by_host[host.lower()] = entry

    peers = data.get("Peer") or {}
    if isinstance(peers, dict):
        for pdata in peers.values():
            if not isinstance(pdata, dict):
                continue
            ips = pdata.get("TailscaleIPs") or []
            ip = str(ips[0]) if ips else ""
            host = str(pdata.get("HostName") or "")
            raw_last_seen = str(pdata.get("LastSeen") or "")
            clean_last_seen = (
                None
                if not raw_last_seen or raw_last_seen.startswith("0001-01-01")
                else raw_last_seen
            )
            entry = {
                "hostname": host,
                "ip": ip,
                "os": str(pdata.get("OS") or "linux").lower(),
                "online": bool(pdata.get("Online", False)),
                "last_seen": clean_last_seen,
                "is_self": False,
            }
            if ip:
                by_ip[ip] = entry
            if host:
                by_host[host.lower()] = entry

    matched_ips: set[str] = set()
    for node in nodes:
        match = by_ip.get(str(node.get("ip") or "")) or by_host.get(
            str(node.get("name") or "").lower().replace("-", " ")
        )
        if match is None:
            # Handle Android naming like "Infinix HOT 60 Pro" -> "infinix-hot-60-pro"
            slug = str(node.get("name") or "").lower()
            for host_key, p_entry in by_host.items():
                if re.sub(r"[^a-z0-9]+", "-", host_key).strip("-") == slug:
                    match = p_entry
                    break
        if match:
            if match["ip"]:
                matched_ips.add(match["ip"])
                node["ip"] = match["ip"]
            node["online"] = match["online"]
            node["os"] = match["os"] or node["os"]
            node["last_seen"] = match["last_seen"]
            if match["is_self"]:
                node["latency_ms"] = 0
            elif not match["online"]:
                node["latency_ms"] = None

    # Measure real TCP latency for online gateway VPS (port 18789)
    for node in nodes:
        if node.get("name") == "vps" and node.get("online") and node.get("ip"):
            rtt = await _tcp_rtt_ms(str(node["ip"]), 18789, timeout=1.2)
            node["latency_ms"] = rtt if rtt is not None else node.get("latency_ms")

    # Include extra Tailscale peers so full mesh visibility matches actual network
    for ip, p_entry in by_ip.items():
        if ip in matched_ips:
            continue
        nodes.append(
            {
                "name": p_entry["hostname"] or ip,
                "ip": ip,
                "role": "peer",
                "os": p_entry["os"],
                "online": p_entry["online"],
                "latency_ms": None,
                "last_seen": p_entry["last_seen"],
                "actions": [],
            }
        )

    return nodes


async def _run_cli_path(
    workspace_dir: Path,
    bin_name: str,
    args: list[str],
    timeout: float = 12.0,
) -> tuple[int, str, str]:
    local_bin = workspace_dir / "bin" / bin_name
    exe = str(local_bin) if local_bin.is_file() else (shutil.which(bin_name) or bin_name)
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as exc:
        return 127, "", str(exc)

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return 124, "", f"{bin_name} timed out after {timeout}s"

    return (
        int(proc.returncode or 0),
        stdout_b.decode("utf-8", errors="replace").strip(),
        stderr_b.decode("utf-8", errors="replace").strip(),
    )


def normalize_gaming_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize gameradar deals --json output so UI charts & Situation cards read unified deals + specials."""
    deals: list[dict[str, Any]] = []
    for item in raw.get("epic_free_now") or []:
        if isinstance(item, dict):
            deals.append(
                {
                    "title": _strip_emojis(str(item.get("title") or "Epic Free Game")),
                    "platform": "Epic Free",
                    "discount_pct": 100,
                    "original_idr": "Paid",
                    "final_idr": "FREE",
                    "end_date": item.get("end_date"),
                    "url": item.get("url"),
                }
            )
    for item in raw.get("steam_idr_specials") or []:
        if isinstance(item, dict):
            deals.append(
                {
                    "title": _strip_emojis(str(item.get("title") or "Steam Special")),
                    "platform": "Steam IDR",
                    "discount_pct": int(item.get("discount_pct") or 0),
                    "original_idr": item.get("original_idr"),
                    "final_idr": item.get("final_idr"),
                    "url": item.get("url"),
                }
            )
    for item in raw.get("epic_upcoming") or []:
        if isinstance(item, dict):
            deals.append(
                {
                    "title": _strip_emojis(str(item.get("title") or "Epic Upcoming")),
                    "platform": "Epic Upcoming",
                    "discount_pct": 100,
                    "final_idr": f"Starts {item.get('start_date') or 'soon'}",
                    "url": item.get("url"),
                }
            )
    return {
        "deals": deals,
        "epic_free_now": raw.get("epic_free_now") or [],
        "epic_upcoming": raw.get("epic_upcoming") or [],
        "steam_idr_specials": raw.get("steam_idr_specials") or [],
        "updated_at": _now_wib_iso(),
    }


def normalize_github_payload(raw_list: list[Any]) -> dict[str, Any]:
    repos: list[dict[str, Any]] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        stars_today_num = _parse_int_metric(item.get("stars_gained"))
        total_stars_num = _parse_int_metric(item.get("total_stars"))
        repos.append(
            {
                "rank": item.get("rank"),
                "repo": str(item.get("repo") or ""),
                "url": item.get("url"),
                "language": str(item.get("language") or "Multi"),
                "total_stars": str(item.get("total_stars") or "-"),
                "total_stars_num": total_stars_num,
                "stars_gained": str(item.get("stars_gained") or "-"),
                "stars_today_num": stars_today_num,
                "description": _strip_emojis(str(item.get("description") or "")),
                "quick_try": str(item.get("quick_try") or ""),
            }
        )
    return {"repos": repos, "updated_at": _now_wib_iso()}


def normalize_doctor_payload(raw: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, str]] = []
    for entry in raw.get("checks") or []:
        if isinstance(entry, (list, tuple)) and len(entry) >= 2:
            raw_status = str(entry[1])
            lower = raw_status.lower()
            if "🔴" in raw_status or "fail" in lower or "inactive" in lower:
                severity = "critical"
            elif "🟡" in raw_status or "missing" in lower or "warning" in lower or "not initialized" in lower or "stale" in lower:
                severity = "warning"
            else:
                severity = "ok"
            checks.append(
                {
                    "name": _strip_emojis(str(entry[0])),
                    "status": _strip_emojis(raw_status),
                    "severity": severity,
                }
            )
    return {
        "timestamp": _strip_emojis(str(raw.get("timestamp") or _now_wib_iso())),
        "checks": checks,
        "healed_actions": [
            _strip_emojis(str(x)) for x in (raw.get("healed_actions") or [])
        ],
    }


class LiveTelemetryService:
    """Maintains rolling real host/router telemetry history and live CLI radar caches."""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = workspace_dir
        self._history: deque[dict[str, Any]] = deque(maxlen=36)
        self._last_sample_mono = 0.0
        self._last_router_probe: dict[str, Any] | None = None
        self._last_router_mono = 0.0

        self.radar_cache: dict[str, Any] = {
            "gaming": None,
            "github": None,
            "campus": None,
            "doctor": None,
            "errors": {},
            "synced_at": None,
        }
        self._radar_last_sync_mono = 0.0

    async def probe_router(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not force
            and self._last_router_probe is not None
            and (now - self._last_router_mono) < 15.0
        ):
            return dict(self._last_router_probe)

        cfg = resolve_provider_config()
        base_url = str(cfg.get("base_url") or "")
        api_key = str(cfg.get("api_key") or "")
        primary_model = (cfg.get("models") or ["deepseek-v4.1-flash:fast"])[0]

        if _is_test_or_disabled():
            res = {
                "reachable": bool(cfg.get("configured")),
                "base_url": base_url,
                "primary_model": primary_model,
                "latency_ms": None,
                "model_count": 0,
                "error": None if cfg.get("configured") else "Probe disabled in test mode",
            }
            self._last_router_probe = res
            self._last_router_mono = now
            return res

        if not api_key:
            res = {
                "reachable": False,
                "base_url": base_url,
                "primary_model": primary_model,
                "latency_ms": None,
                "model_count": 0,
                "error": "No router API key configured",
            }
            self._last_router_probe = res
            self._last_router_mono = now
            return res

        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=3.5) as client:
                resp = await client.get(
                    f"{base_url.rstrip('/')}/models",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "User-Agent": "aoi/1.0",
                    },
                )
            elapsed_ms = max(1, int((time.monotonic() - t0) * 1000))
            if resp.status_code != 200:
                res = {
                    "reachable": False,
                    "base_url": base_url,
                    "primary_model": primary_model,
                    "latency_ms": elapsed_ms,
                    "model_count": 0,
                    "error": f"HTTP {resp.status_code}",
                }
            else:
                body = resp.json()
                data_list = body.get("data") if isinstance(body, dict) else []
                deepseek_ids = [
                    str(item.get("id"))
                    for item in (data_list or [])
                    if isinstance(item, dict) and "deepseek" in str(item.get("id") or "").lower()
                ]
                res = {
                    "reachable": True,
                    "base_url": base_url,
                    "primary_model": primary_model,
                    "latency_ms": elapsed_ms,
                    "model_count": len(data_list or []),
                    "deepseek_models": deepseek_ids,
                    "error": None,
                }
        except (httpx.RequestError, ValueError) as exc:
            res = {
                "reachable": False,
                "base_url": base_url,
                "primary_model": primary_model,
                "latency_ms": None,
                "model_count": 0,
                "error": type(exc).__name__,
            }

        self._last_router_probe = res
        self._last_router_mono = now
        return dict(res)

    async def get_live_snapshot(
        self,
        base_nodes: list[dict[str, Any]],
        force: bool = False,
    ) -> dict[str, Any]:
        host = collect_host_metrics()
        router, nodes = await asyncio.gather(
            self.probe_router(force=force),
            probe_tailscale_nodes(base_nodes),
        )

        gateway_node = next((n for n in nodes if n.get("name") == "vps"), None)
        gateway_ms = gateway_node.get("latency_ms") if gateway_node else None
        online_count = sum(1 for n in nodes if n.get("online"))

        now = time.monotonic()
        if force or not self._history or (now - self._last_sample_mono) >= 3.0:
            self._last_sample_mono = now
            self._history.append(
                {
                    "time": _now_wib_label(),
                    "cpu_load_pct": host["cpu_load_pct"],
                    "mem_pct": host["mem_pct"],
                    "swap_pct": host["swap_pct"],
                    "disk_pct": host["disk_pct"],
                    "router_ms": router.get("latency_ms") or 0,
                    "gateway_ms": gateway_ms or 0,
                    "nodes_online": online_count,
                }
            )

        return {
            "ok": True,
            "timestamp": _now_wib_iso(),
            "host": host,
            "router": router,
            "nodes": nodes,
            "nodes_summary": {"online": online_count, "total": len(nodes)},
            "history": list(self._history),
        }

    async def sync_radar(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if (
            not force
            and self.radar_cache["synced_at"] is not None
            and (now - self._radar_last_sync_mono) < 120.0
        ):
            return copy.deepcopy(self.radar_cache)

        if _is_test_or_disabled():
            return copy.deepcopy(self.radar_cache)

        errors: dict[str, str] = {}

        async def _fetch_gaming() -> None:
            rc, out, err = await _run_cli_path(self.workspace_dir, "gameradar", ["deals", "--json"], timeout=14.0)
            if rc == 0 and out:
                try:
                    raw = json.loads(out)
                    if isinstance(raw, dict):
                        self.radar_cache["gaming"] = normalize_gaming_payload(raw)
                        return
                except json.JSONDecodeError:
                    pass
            errors["gaming"] = err or f"gameradar exited {rc}"

        async def _fetch_github() -> None:
            rc, out, err = await _run_cli_path(self.workspace_dir, "ghradar", ["trending", "--json"], timeout=14.0)
            if rc == 0 and out:
                try:
                    raw = json.loads(out)
                    if isinstance(raw, list):
                        self.radar_cache["github"] = normalize_github_payload(raw)
                        return
                except json.JSONDecodeError:
                    pass
            errors["github"] = err or f"ghradar exited {rc}"

        async def _fetch_campus() -> None:
            rc, out, err = await _run_cli_path(self.workspace_dir, "kulon", ["json"], timeout=12.0)
            if rc == 0 and out:
                try:
                    raw = json.loads(out)
                    if isinstance(raw, dict):
                        self.radar_cache["campus"] = raw
                        return
                except json.JSONDecodeError:
                    pass
            if err or rc != 0:
                errors["campus"] = _strip_emojis(err or out or f"kulon exited {rc}")[:140]

        async def _fetch_doctor() -> None:
            rc, out, err = await _run_cli_path(self.workspace_dir, "friday-doctor", ["--json"], timeout=10.0)
            if rc == 0 and out:
                try:
                    raw = json.loads(out)
                    if isinstance(raw, dict):
                        self.radar_cache["doctor"] = normalize_doctor_payload(raw)
                        return
                except json.JSONDecodeError:
                    pass
            errors["doctor"] = err or f"friday-doctor exited {rc}"

        await asyncio.gather(_fetch_gaming(), _fetch_github(), _fetch_campus(), _fetch_doctor())
        self.radar_cache["errors"] = errors
        self.radar_cache["synced_at"] = _now_wib_iso()
        self._radar_last_sync_mono = time.monotonic()
        return copy.deepcopy(self.radar_cache)

    async def heal_doctor(self) -> dict[str, Any]:
        if _is_test_or_disabled():
            return {"checks": [], "healed_actions": [], "timestamp": _now_wib_iso()}
        rc, out, err = await _run_cli_path(self.workspace_dir, "friday-doctor", ["--heal", "--json"], timeout=15.0)
        if rc == 0 and out:
            try:
                raw = json.loads(out)
                if isinstance(raw, dict):
                    normalized = normalize_doctor_payload(raw)
                    self.radar_cache["doctor"] = normalized
                    return normalized
            except json.JSONDecodeError:
                pass
        return {
            "timestamp": _now_wib_iso(),
            "checks": [],
            "healed_actions": [],
            "error": err or out or f"friday-doctor exited {rc}",
        }


async def _fetch_json_url(url: str, timeout: float = 2.2) -> dict[str, Any] | list[Any] | None:
    try:
        async with httpx.AsyncClient(timeout=timeout, verify=False) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return resp.json()
    except (httpx.RequestError, ValueError):
        return None
    return None


async def _probe_glass_local() -> dict[str, Any]:
    active = "unknown"
    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl",
            "--user",
            "is-active",
            "glass.service",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=2.0)
        active = out_b.decode("utf-8", errors="replace").strip() or "inactive"
    except Exception:
        active = "unavailable"

    https_ok = False
    try:
        async with httpx.AsyncClient(timeout=1.5, verify=False) as client:
            r = await client.get("https://100.88.133.115:8443/")
            https_ok = r.status_code < 500
    except httpx.RequestError:
        https_ok = False

    return {
        "service": active,
        "port_8443_reachable": https_ok,
        "url": GLASS_MUTLAK_URL,
    }


async def _exec_short(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        txt = (out_b or err_b).decode("utf-8", errors="replace").strip()
        return int(proc.returncode or 0), txt
    except Exception:
        return 1, ""


async def _probe_openclaw_vps_ssh() -> dict[str, Any]:
    """Read real VPS CPU, RAM, swap, root disk, uptime, and Docker status over passwordless SSH."""
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=3",
        "-o",
        "StrictHostKeyChecking=no",
        "ubuntu@100.103.133.90",
        "uptime; echo '---SEP---'; free -m; echo '---SEP---'; df -k /; echo '---SEP---'; docker ps --format '{{.Names}}|{{.Status}}' 2>/dev/null || true",
    ]
    rc, raw = await _exec_short(cmd, timeout=5.0)
    if rc != 0 or "---SEP---" not in raw:
        return {"ssh_ok": False}

    parts = [p.strip() for p in raw.split("---SEP---")]
    uptime_line = parts[0] if len(parts) > 0 else ""
    mem_block = parts[1] if len(parts) > 1 else ""
    df_block = parts[2] if len(parts) > 2 else ""
    docker_block = parts[3] if len(parts) > 3 else ""

    mem_total = mem_used = swap_total = swap_used = 0
    for ln in mem_block.splitlines():
        cols = ln.split()
        if ln.startswith("Mem:") and len(cols) >= 3:
            mem_total, mem_used = int(cols[1]), int(cols[2])
        elif ln.startswith("Swap:") and len(cols) >= 3:
            swap_total, swap_used = int(cols[1]), int(cols[2])

    disk_total_gb = disk_used_gb = disk_free_gb = 0.0
    disk_pct = 0.0
    for ln in df_block.splitlines()[1:]:
        cols = ln.split()
        if len(cols) >= 5:
            disk_total_gb = round(int(cols[1]) / (1024**2), 1)
            disk_used_gb = round(int(cols[2]) / (1024**2), 1)
            disk_free_gb = round(int(cols[3]) / (1024**2), 1)
            disk_pct = float(cols[4].rstrip("%"))
            break

    containers = [ln.replace("|", ": ") for ln in docker_block.splitlines() if ln.strip()]
    return {
        "ssh_ok": True,
        "uptime": uptime_line,
        "mem_used_mb": mem_used,
        "mem_total_mb": mem_total,
        "mem_pct": round((mem_used / mem_total) * 100.0, 1) if mem_total else 0.0,
        "swap_used_mb": swap_used,
        "swap_total_mb": swap_total,
        "disk_used_gb": disk_used_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "disk_pct": disk_pct,
        "docker_containers": containers,
    }


async def _probe_fedora_extras() -> dict[str, Any]:
    """Read local battery, media player, audio sink volume, and top RAM processes on Fedora."""
    battery_info: dict[str, Any] = {}
    for bat_dir in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            cap = (bat_dir / "capacity").read_text(encoding="utf-8").strip()
            stat = (bat_dir / "status").read_text(encoding="utf-8").strip()
            battery_info = {"name": bat_dir.name, "capacity_pct": int(cap), "status": stat}
            break
        except (OSError, ValueError):
            continue

    (_, media_status), (_, media_meta), (_, vol_raw), (_, ps_raw) = await asyncio.gather(
        _exec_short(["/usr/bin/playerctl", "status"], timeout=1.5),
        _exec_short(["/usr/bin/playerctl", "metadata", "--format", "{{artist}} - {{title}}"], timeout=1.5),
        _exec_short(["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], timeout=1.5),
        _exec_short(["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-%mem"], timeout=2.0),
    )

    top_procs = [ln.strip() for ln in ps_raw.splitlines()[:7]] if ps_raw else []
    return {
        "battery": battery_info or None,
        "media": {
            "status": media_status or "No players",
            "track": media_meta or None,
        },
        "volume": vol_raw or None,
        "top_processes": top_procs,
    }


async def _probe_tailscale_ping(ip: str) -> str | None:
    ts_bin = shutil.which("tailscale")
    if not ts_bin or not ip or ip == "mobile":
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            ts_bin,
            "ping",
            "--c",
            "1",
            "--timeout",
            "2s",
            ip,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=3.0)
        txt = (out_b or err_b).decode("utf-8", errors="replace").strip()
        first_line = txt.splitlines()[0] if txt else None
        return first_line
    except Exception:
        return None


async def probe_device_ecosystem(base_nodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Live ecosystem check across Fedora laptop, OpenClaw/Monitor VPS nodes, Desktop PC, and Infinix phone."""
    if _is_test_or_disabled():
        return {
            "timestamp": _now_wib_iso(),
            "laptop_fedora": collect_host_metrics(),
            "nodes": copy.deepcopy(base_nodes),
            "test_mode": True,
        }

    host_metrics = collect_host_metrics()
    (
        nodes,
        glass_info,
        fedora_extras,
        gateway_health,
        vps_ssh,
        beszel_health,
        glances_cpu,
        glances_mem,
        glances_fs,
        phone_ping,
    ) = await asyncio.gather(
        probe_tailscale_nodes(base_nodes),
        _probe_glass_local(),
        _probe_fedora_extras(),
        _fetch_json_url("http://100.103.133.90:18789/health", timeout=2.0),
        _probe_openclaw_vps_ssh(),
        _fetch_json_url("http://100.76.190.18:4567/api/health", timeout=2.0),
        _fetch_json_url("http://100.76.190.18:61208/api/3/quicklook", timeout=2.0),
        _fetch_json_url("http://100.76.190.18:61208/api/3/mem", timeout=2.0),
        _fetch_json_url("http://100.76.190.18:61208/api/3/fs", timeout=2.0),
        _probe_tailscale_ping("100.104.42.103"),
    )

    vps_gateway_node = next((n for n in nodes if n.get("name") == "vps"), None)
    monitor_vps_node = next((n for n in nodes if n.get("name") == "VM-0-9-ubuntu"), None)
    phone_node = next((n for n in nodes if n.get("name") == "infinix-hot-60-pro"), None)
    pc_node = next((n for n in nodes if n.get("name") == "DESKTOP-8M96RAT"), None)

    root_fs = None
    if isinstance(glances_fs, list):
        root_fs = next(
            (fs for fs in glances_fs if isinstance(fs, dict) and fs.get("mnt_point") == "/"),
            glances_fs[0] if glances_fs else None,
        )

    return {
        "timestamp": _now_wib_iso(),
        "laptop_fedora": {
            "ip": "100.88.133.115",
            "online": True,
            **host_metrics,
            **fedora_extras,
            "glass": glass_info,
        },
        "vps_openclaw_gateway": {
            "name": "VM-0-4-ubuntu (vps)",
            "ip": "100.103.133.90",
            "online": bool(vps_gateway_node and vps_gateway_node.get("online")),
            "tcp_18789_rtt_ms": vps_gateway_node.get("latency_ms") if vps_gateway_node else None,
            "gateway_health": gateway_health,
            **vps_ssh,
        },
        "vps_monitor_beszel": {
            "name": "VM-0-9-ubuntu",
            "ip": "100.76.190.18",
            "online": bool(monitor_vps_node and monitor_vps_node.get("online")),
            "beszel_hub_healthy": bool(isinstance(beszel_health, dict) and beszel_health.get("code") == 200),
            "cpu_pct": glances_cpu.get("cpu") if isinstance(glances_cpu, dict) else None,
            "mem_pct": glances_mem.get("percent") if isinstance(glances_mem, dict) else None,
            "mem_used_mb": round(glances_mem["used"] / (1024**2)) if isinstance(glances_mem, dict) and "used" in glances_mem else None,
            "mem_total_mb": round(glances_mem["total"] / (1024**2)) if isinstance(glances_mem, dict) and "total" in glances_mem else None,
            "disk_pct": root_fs.get("percent") if isinstance(root_fs, dict) else None,
            "disk_free_gb": round(root_fs["free"] / (1024**3), 1) if isinstance(root_fs, dict) and "free" in root_fs else None,
        },
        "phone_infinix": {
            "name": "Infinix HOT 60 Pro",
            "ip": phone_node.get("ip") if phone_node else "100.104.42.103",
            "online": bool(phone_node and phone_node.get("online")),
            "tailscale_ping": phone_ping,
        },
        "desktop_pc": {
            "name": "DESKTOP-8M96RAT",
            "ip": pc_node.get("ip") if pc_node else "100.109.154.23",
            "online": bool(pc_node and pc_node.get("online")),
            "last_seen": pc_node.get("last_seen") if pc_node else None,
        },
    }

