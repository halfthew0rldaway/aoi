from __future__ import annotations

import asyncio
import json
from typing import Any

ALLOWED_PROTOCOLS: frozenset[str] = frozenset(
    {"normal", "workshop", "afterhours", "barndoor", "ghost"}
)

PC_LAUNCH_APPS: frozenset[str] = frozenset({"steam", "discord", "spotify", "code"})

PC_KILL_PROCESSES: frozenset[str] = frozenset(
    {
        "steam",
        "VALORANT",
        "LeagueClient",
        "cs2",
        "GenshinImpact",
        "RobloxPlayerBeta",
        "chrome",
        "discord",
        "spotify",
        "code",
    }
)

NODE_ALLOWED_ACTIONS: dict[str, frozenset[str]] = {
    "vps": frozenset({"doctor_heal"}),
    "fedora": frozenset({"kulon_sync"}),
    "DESKTOP-8M96RAT": frozenset({"pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"}),
    "infinix-hot-60-pro": frozenset(),
}

DEFAULT_NODES: list[dict[str, Any]] = [
    {
        "name": "vps",
        "ip": "100.111.24.88",
        "role": "gateway",
        "os": "linux",
        "online": True,
        "latency_ms": 1,
        "last_seen": None,
        "actions": ["doctor_heal"],
    },
    {
        "name": "fedora",
        "ip": "100.88.133.115",
        "role": "workstation",
        "os": "linux",
        "online": True,
        "latency_ms": 18,
        "last_seen": None,
        "actions": ["kulon_sync"],
    },
    {
        "name": "DESKTOP-8M96RAT",
        "ip": "100.109.154.23",
        "role": "desktop",
        "os": "windows",
        "online": False,
        "latency_ms": None,
        "last_seen": None,
        "actions": ["pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"],
    },
    {
        "name": "infinix-hot-60-pro",
        "ip": "mobile",
        "role": "mobile",
        "os": "android",
        "online": True,
        "latency_ms": 42,
        "last_seen": None,
        "actions": [],
    },
]


def validate_node_action(node: str, action: str, target: str | None = None) -> None:
    if node not in NODE_ALLOWED_ACTIONS:
        raise ValueError(f"Unknown node: {node}")
    allowed = NODE_ALLOWED_ACTIONS[node]
    if action not in allowed:
        raise ValueError(f"Action '{action}' is not allowed on node '{node}'")
    if action == "pc_launch":
        if not target or target not in PC_LAUNCH_APPS:
            raise ValueError(f"Target '{target}' is not in PC_LAUNCH_APPS allowlist")
    elif action == "pc_kill":
        if not target or target not in PC_KILL_PROCESSES:
            raise ValueError(f"Target '{target}' is not in PC_KILL_PROCESSES allowlist")
    elif target:
        raise ValueError(f"Action '{action}' does not accept a target argument")


async def run_cli_exec(args: list[str], timeout: float = 20.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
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
        return 124, "", f"Command timed out after {timeout}s"

    return (
        int(proc.returncode or 0),
        stdout_b.decode("utf-8", errors="replace").strip(),
        stderr_b.decode("utf-8", errors="replace").strip(),
    )


async def run_cli_json(args: list[str], timeout: float = 20.0) -> dict[str, Any] | list[Any] | None:
    rc, stdout, _ = await run_cli_exec(args, timeout=timeout)
    if rc != 0 or not stdout:
        return None
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return None


async def run_protocol(mode: str, hours: float | None = None) -> dict[str, Any] | None:
    if mode not in ALLOWED_PROTOCOLS:
        raise ValueError(f"Unsupported protocol mode: {mode}")
    cmd = ["friday-protocol", mode]
    if hours is not None:
        cmd.extend(["--hours", str(hours)])
    await run_cli_exec(cmd)
    return await run_cli_json(["friday-protocol", "--json"])


async def run_sentinel() -> dict[str, Any] | None:
    data = await run_cli_json(["friday-sentinel", "--json"])
    return data if isinstance(data, dict) else None


async def run_doctor_heal() -> dict[str, Any]:
    rc, stdout, stderr = await run_cli_exec(["friday-doctor", "--heal", "--json"])
    if rc == 0 and stdout:
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {"returncode": rc, "stdout": stdout, "stderr": stderr}


async def run_verify_arbitrage() -> list[dict[str, Any]]:
    data = await run_cli_json(["friday-verify", "--arbitrage", "--json"])
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get("models"), list):
        return data["models"]
    return []


async def run_graph_predict(scenario: str) -> list[dict[str, Any]]:
    data = await run_cli_json(["friday-graph", "predict", scenario, "--json"])
    return data if isinstance(data, list) else []


async def run_graph_link(
    cause: str, relation: str, effect: str, confidence: float = 0.8
) -> dict[str, Any] | None:
    rc, stdout, _ = await run_cli_exec(
        ["friday-graph", "link", cause, effect, "--rel", relation, "--conf", str(confidence)]
    )
    if rc != 0:
        return None
    try:
        parsed = json.loads(stdout) if stdout else None
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


async def run_learn_forget(query: str) -> int:
    rc, stdout, _ = await run_cli_exec(["friday-learn", "forget", query])
    if rc != 0:
        return 0
    try:
        parsed = json.loads(stdout) if stdout else {}
        if isinstance(parsed, dict) and "removed" in parsed:
            return int(parsed["removed"])
    except (json.JSONDecodeError, ValueError):
        pass
    return 1


async def run_sim(scenario: str) -> dict[str, Any] | None:
    data = await run_cli_json(["friday-sim", scenario, "--json"], timeout=30.0)
    return data if isinstance(data, dict) else None


async def run_council(topic: str) -> dict[str, Any] | None:
    data = await run_cli_json(["friday-council", topic, "--json"], timeout=45.0)
    return data if isinstance(data, dict) else None


async def run_node_action(
    node: str,
    action: str,
    target: str | None = None,
) -> dict[str, Any]:
    validate_node_action(node, action, target)

    if node == "vps" and action == "doctor_heal":
        return await run_doctor_heal()

    if node == "fedora" and action == "kulon_sync":
        rc, stdout, stderr = await run_cli_exec(
            ["openclaw", "nodes", "run", "--node", "fedora", "systemctl", "--user", "start", "kulon-sync.service"]
        )
        return {"returncode": rc, "stdout": stdout, "stderr": stderr}

    # DESKTOP-8M96RAT actions routed via openclaw node exec with allowlisted args only
    cmd = ["openclaw", "nodes", "run", "--node", "DESKTOP-8M96RAT", action]
    if target:
        cmd.append(target)
    rc, stdout, stderr = await run_cli_exec(cmd)
    return {"returncode": rc, "stdout": stdout, "stderr": stderr}
