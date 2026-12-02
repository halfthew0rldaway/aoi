"""Tests for AOI <-> OpenClaw Capability Unification, Direct Tool Invocation,
Security Boundaries, Circular Delegation Guards, and Workspace Skill Sharing.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from friday_tools import execute_friday_tool
from openclaw_bridge import (
    AOI_OWNED_OVERLAP_TOOLS,
    CAPABILITY_OWNERSHIP_MATRIX,
    DENIED_OPENCLAW_TOOLS,
    MAX_DELEGATION_DEPTH,
    OPENCLAW_TOOL_PREFIX,
    OpenClawBridge,
)
from snapshot_store import SnapshotStore
from tools.discovery import discover_tools


def _write_fake_openclaw_config(tmp_path: Path, token: str = "oc-secret-token-xyz", port: int = 18789) -> Path:
    cfg_path = tmp_path / "openclaw.json"
    cfg_path.write_text(
        json.dumps(
            {
                "gateway": {
                    "mode": "local",
                    "port": port,
                    "auth": {"mode": "token", "token": token},
                },
                "plugins": {
                    "allow": ["workboard", "memory-wiki", "agntdata-youtube", "tokenjuice"],
                    "deny": ["browser"],
                },
            }
        ),
        encoding="utf-8",
    )
    return cfg_path


def _sample_plugins_and_catalog() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    plugins_raw = [
        {
            "id": "workboard",
            "name": "Workboard",
            "status": "loaded",
            "origin": "bundled",
            "toolNames": ["workboard_list", "workboard_create"],
            "description": "Task board cards",
        },
        {
            "id": "memory-wiki",
            "name": "Memory Wiki",
            "status": "loaded",
            "origin": "bundled",
            "toolNames": ["wiki_status", "wiki_search", "wiki_apply"],
            "description": "Isolated wiki vault",
        },
        {
            "id": "agntdata-youtube",
            "name": "YouTube Data",
            "status": "loaded",
            "origin": "global",
            "toolNames": [],
            "description": "YouTube tools via agntdata",
        },
        {
            "id": "tokenjuice",
            "name": "TokenJuice",
            "status": "loaded",
            "origin": "global",
            "hookNames": ["agentToolResultMiddleware"],
            "toolNames": [],
            "description": "Compacts OpenClaw exec outputs",
        },
        {
            "id": "telegram",
            "name": "Telegram",
            "status": "loaded",
            "origin": "bundled",
            "channels": ["telegram"],
            "toolNames": [],
        },
    ]
    effective_groups = [
        {
            "id": "core",
            "source": "core",
            "tools": [
                {"id": "exec", "label": "Exec", "description": "Run shell command"},
                {"id": "browser", "label": "Browser", "description": "Control browser"},
                {"id": "agents_list", "label": "Agents List", "description": "List agents"},
            ],
        },
        {
            "id": "workboard",
            "source": "plugin",
            "tools": [
                {"id": "workboard_list", "pluginId": "workboard", "label": "Workboard List", "description": "List workboard cards"},
                {"id": "workboard_create", "pluginId": "workboard", "label": "Workboard Create", "description": "Create workboard card"},
            ],
        },
    ]
    catalog_groups = [
        {
            "id": "plugin:memory-wiki",
            "source": "plugin",
            "tools": [
                {"id": "wiki_status", "label": "Wiki Status", "description": "Inspect OpenClaw memory wiki status"},
                {"id": "wiki_search", "label": "Wiki Search", "description": "Search OpenClaw memory wiki"},
                {"id": "wiki_apply", "label": "Wiki Apply", "description": "Mutate wiki note"},
            ],
        }
    ]
    return plugins_raw, effective_groups, catalog_groups


def test_build_snapshot_classifies_plugins_and_enforces_ownership_policy(tmp_path: Path) -> None:
    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])
    plugins_raw, effective_groups, catalog_groups = _sample_plugins_and_catalog()

    snap = bridge._build_snapshot(
        gw_url="http://127.0.0.1:18789",
        gw_healthy=True,
        has_token=True,
        oc_bin_found=True,
        plugins_allow=["workboard", "memory-wiki", "agntdata-youtube", "tokenjuice"],
        plugins_raw=plugins_raw,
        effective_groups=effective_groups,
        catalog_groups=catalog_groups,
    )

    assert snap["ok"] is True
    assert snap["gateway_token_configured"] is True
    assert "oc-secret-token-xyz" not in json.dumps(snap)
    assert snap["ownership_matrix"] == CAPABILITY_OWNERSHIP_MATRIX

    classifications = {p["id"]: p["classification"] for p in snap["enabled_plugins"]}
    assert classifications["workboard"] == "callable_tools"
    assert classifications["memory-wiki"] == "callable_tools"
    assert classifications["agntdata-youtube"] == "unconfigured_tool_plugin"
    assert classifications["tokenjuice"] == "runtime_hook"
    assert classifications["telegram"] == "channel_plugin"

    caps = {c["openclaw_tool_id"]: c for c in snap["capabilities"]}
    assert caps["exec"]["authorized_direct"] is False
    assert caps["exec"]["policy_reason"] == "denied_by_aoi_security_policy"
    assert caps["browser"]["authorized_direct"] is False
    assert caps["browser"]["policy_reason"] == "aoi_primary_owner"
    assert caps["workboard_list"]["authorized_direct"] is True
    assert caps["workboard_list"]["mutating"] is False
    assert caps["workboard_create"]["authorized_direct"] is True
    assert caps["workboard_create"]["mutating"] is True
    assert caps["wiki_status"]["authorized_direct"] is True
    assert caps["wiki_status"]["mutating"] is False
    assert caps["agents_list"]["authorized_direct"] is True
    assert caps["agents_list"]["mutating"] is False


def test_unified_discover_tools_merges_aoi_and_openclaw_schemas(tmp_path: Path) -> None:
    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])
    plugins_raw, effective_groups, catalog_groups = _sample_plugins_and_catalog()
    snap = bridge._build_snapshot(
        gw_url="http://127.0.0.1:18789",
        gw_healthy=True,
        has_token=True,
        oc_bin_found=True,
        plugins_allow=["workboard", "memory-wiki"],
        plugins_raw=plugins_raw,
        effective_groups=effective_groups,
        catalog_groups=catalog_groups,
    )
    bridge._cached_snapshot = snap
    bridge._cache_ts = 1e12  # warm cache

    ext_schemas = bridge.get_callable_schemas()
    ext_names = {s["function"]["name"] for s in ext_schemas}
    assert f"{OPENCLAW_TOOL_PREFIX}workboard_list" in ext_names
    assert f"{OPENCLAW_TOOL_PREFIX}wiki_status" in ext_names
    assert f"{OPENCLAW_TOOL_PREFIX}exec" not in ext_names
    assert f"{OPENCLAW_TOOL_PREFIX}browser" not in ext_names

    from tools.schemas import FRIDAY_TOOL_SCHEMAS

    # Search by query finds dynamic OpenClaw tool alongside AOI tools
    payload, selected = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="workboard cards",
        external_schemas=ext_schemas,
        max_results=6,
    )
    found_names = [f["name"] for f in payload["discovered"]]
    assert "openclaw__workboard_list" in found_names
    wb_entry = next(f for f in payload["discovered"] if f["name"] == "openclaw__workboard_list")
    assert wb_entry["provider"] == "openclaw_gateway"
    assert wb_entry["mutating"] is False
    # Returned OpenAI schemas must strip internal _aoi_meta
    assert all("_aoi_meta" not in s for s in selected)

    # Domain filter "openclaw" returns both AOI OpenClaw bridge tools and dynamic plugin tools
    by_domain_payload, _ = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="openclaw plugin",
        domain="openclaw",
        external_schemas=ext_schemas,
        max_results=10,
    )
    domain_names = {f["name"] for f in by_domain_payload["discovered"]}
    assert "list_openclaw_capabilities" in domain_names
    assert "openclaw__wiki_status" in domain_names


def test_direct_http_tools_invoke_succeeds_without_second_llm_turn(tmp_path: Path) -> None:
    cfg_path = _write_fake_openclaw_config(tmp_path, token="top-secret-gw-tok")
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "ok": True,
        "result": {
            "content": [{"type": "text", "text": '{"cards": [{"id": "c1", "title": "Review PR"}]}'}],
            "details": {"cards": [{"id": "c1", "title": "Review PR"}]},
        },
    }
    captured_call: dict[str, Any] = {}

    async def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any]) -> Any:
        captured_call["url"] = url
        captured_call["headers"] = headers
        captured_call["json"] = json
        return mock_resp

    mock_client = AsyncMock()
    mock_client.post.side_effect = _fake_post
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False

    with patch("openclaw_bridge.httpx.AsyncClient", return_value=mock_client):
        result = asyncio.run(
            bridge.invoke_openclaw_tool(
                "openclaw__workboard_list",
                {"status": "open"},
                correlation_id="corr-123",
                delegation_depth=0,
            )
        )

    assert result["ok"] is True
    assert result["provider"] == "openclaw_gateway"
    assert result["execution_path"] == "direct_tools_invoke"
    assert result["trust_level"] == "untrusted_openclaw_tool"
    assert result["tool"] == "workboard_list"
    assert "Review PR" in (result["text"] or "")
    assert captured_call["url"] == "http://127.0.0.1:18789/tools/invoke"
    assert captured_call["headers"]["Authorization"] == "Bearer top-secret-gw-tok"
    assert captured_call["headers"]["X-AOI-Correlation-Id"] == "corr-123"
    assert captured_call["headers"]["X-AOI-Delegation-Depth"] == "1"
    assert captured_call["json"] == {"tool": "workboard_list", "args": {"status": "open"}, "sessionKey": "main"}
    # Secret token never appears in return payload
    assert "top-secret-gw-tok" not in json.dumps(result)


def test_direct_invoke_enforces_security_and_circular_delegation_guards(tmp_path: Path) -> None:
    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])

    # 1. Denied dangerous core tools
    for tool_id in ("exec", "secrets", "gateway", "message", "write"):
        assert tool_id in DENIED_OPENCLAW_TOOLS
        res = asyncio.run(bridge.invoke_openclaw_tool(f"openclaw__{tool_id}", {}))
        assert res["ok"] is False
        assert res["error"] == "unauthorized_openclaw_tool"

    # 2. AOI-owned overlap tools
    for overlap in ("browser", "memory_search", "web_search", "pdf"):
        assert overlap in AOI_OWNED_OVERLAP_TOOLS
        res = asyncio.run(bridge.invoke_openclaw_tool(overlap, {}))
        assert res["ok"] is False
        assert res["error"] == "aoi_primary_owner"

    # 3. Mutating OpenClaw plugin tool blocked by default unless allow_mutating=True
    res_mut = asyncio.run(bridge.invoke_openclaw_tool("openclaw__workboard_create", {"title": "New"}))
    assert res_mut["ok"] is False
    assert res_mut["error"] == "mutating_tool_requires_authorization"

    # 4. Max delegation depth guard
    res_depth = asyncio.run(
        bridge.invoke_openclaw_tool("openclaw__workboard_list", {}, delegation_depth=MAX_DELEGATION_DEPTH)
    )
    assert res_depth["ok"] is False
    assert res_depth["error"] == "circular_delegation_prevented"

    # 5. Re-entrant correlation ID guard
    bridge._active_correlations.add("loop-corr-1")
    try:
        res_reentrant = asyncio.run(
            bridge.invoke_openclaw_tool("openclaw__workboard_list", {}, correlation_id="loop-corr-1")
        )
        assert res_reentrant["ok"] is False
        assert res_reentrant["error"] == "circular_delegation_prevented"
    finally:
        bridge._active_correlations.discard("loop-corr-1")

    # 6. Nested agent delegation is strictly forbidden
    res_nested_agent = asyncio.run(bridge.delegate_agent_task("do something", delegation_depth=1))
    assert res_nested_agent["ok"] is False
    assert res_nested_agent["error"] == "circular_delegation_prevented"


def test_direct_invoke_graceful_degradation_when_gateway_unreachable(tmp_path: Path) -> None:
    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])

    mock_client = AsyncMock()
    mock_client.post.side_effect = httpx.ConnectError("Connection refused")
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False

    with patch("openclaw_bridge.httpx.AsyncClient", return_value=mock_client):
        res = asyncio.run(bridge.invoke_openclaw_tool("openclaw__wiki_status", {}))

    assert res["ok"] is False
    assert res["provider"] == "openclaw_gateway"
    assert "gateway_unreachable" in str(res["error"])


def test_workspace_skills_listing_reading_and_traversal_protection(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    skill_dir = ws / "skills" / "youtube-summarizer"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: YouTube Summarizer\ndescription: Summarize YouTube transcripts\n---\n\n# Steps\n1. Fetch transcript.\n",
        encoding="utf-8",
    )

    bridge = OpenClawBridge(ws, config_paths=[])
    skills = bridge.list_workspace_skills()
    assert len(skills) == 1
    assert skills[0]["slug"] == "youtube-summarizer"
    assert skills[0]["name"] == "YouTube Summarizer"

    read_ok = bridge.read_workspace_skill("youtube-summarizer")
    assert read_ok["ok"] is True
    assert "Fetch transcript" in read_ok["content"]

    # Path traversal must be rejected cleanly
    traversal = bridge.read_workspace_skill("../../etc/passwd")
    assert traversal["ok"] is False


def test_friday_tools_executes_openclaw_bridge_tools_and_direct_prefix(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / "skills" / "demo-skill").mkdir(parents=True)
    (ws / "skills" / "demo-skill" / "SKILL.md").write_text("---\nname: Demo\n---\nDemo instructions", encoding="utf-8")

    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(ws, config_paths=[cfg_path])
    store = SnapshotStore(ws)

    # 1. read_openclaw_skill via execute_friday_tool
    out_skill = json.loads(
        asyncio.run(
            execute_friday_tool(
                "read_openclaw_skill",
                {"slug": "demo-skill"},
                store=store,
                openclaw_bridge=bridge,
            )
        )
    )
    assert out_skill["ok"] is True
    assert "Demo instructions" in out_skill["content"]

    # 2. Direct openclaw__* tool execution routes to OpenClawBridge.invoke_openclaw_tool
    with patch.object(
        bridge,
        "invoke_openclaw_tool",
        new=AsyncMock(return_value={"ok": True, "execution_path": "direct_tools_invoke", "tool": "wiki_status", "text": "isolated"}),
    ) as mock_inv:
        out_tool = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "openclaw__wiki_status",
                    {},
                    store=store,
                    openclaw_bridge=bridge,
                    correlation_id="turn-42",
                    delegation_depth=0,
                )
            )
        )
    assert out_tool["ok"] is True
    assert out_tool["execution_path"] == "direct_tools_invoke"
    mock_inv.assert_awaited_once()


def test_openclaw_api_endpoints_auth_and_policy_enforcement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from friday_api import create_app

    monkeypatch.setenv("FRIDAY_API_TOKEN", "test-operator-token-abc")
    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False)

    # Inject a test OpenClaw config with a dummy gateway token so we can test redaction & invocation
    cfg_path = _write_fake_openclaw_config(tmp_path, token="never-expose-gw-token")
    app.state.ctx.openclaw_bridge = OpenClawBridge(tmp_path / "ws", config_paths=[cfg_path])

    with TestClient(app) as client:
        # 1. GET /api/openclaw/capabilities works and never exposes gateway token
        resp = client.get("/api/openclaw/capabilities")
        assert resp.status_code == 200
        body = resp.json()
        assert body["ok"] is True
        assert body["gateway_token_configured"] is True
        assert "never-expose-gw-token" not in resp.text
        assert len(body["ownership_matrix"]) >= 8

        # 2. Unauthenticated POST /api/openclaw/refresh and /api/openclaw/invoke are rejected (401)
        assert client.post("/api/openclaw/refresh").status_code == 401
        assert client.post("/api/openclaw/invoke", json={"tool": "workboard_list", "args": {}}).status_code == 401

        auth_headers = {"Authorization": "Bearer test-operator-token-abc"}

        # 3. Authenticated refresh succeeds
        r_ref = client.post("/api/openclaw/refresh", headers=auth_headers)
        assert r_ref.status_code == 200
        assert r_ref.json()["ok"] is True

        # 4. Denied tool returns HTTP 403
        r_denied = client.post(
            "/api/openclaw/invoke",
            headers=auth_headers,
            json={"tool": "exec", "args": {"cmd": "id"}},
        )
        assert r_denied.status_code == 403
        assert r_denied.json()["error"] == "unauthorized_openclaw_tool"

        # 5. Circular delegation header returns HTTP 403
        r_loop = client.post(
            "/api/openclaw/invoke",
            headers={**auth_headers, "X-AOI-Delegation-Depth": "2"},
            json={"tool": "workboard_list", "args": {}},
        )
        assert r_loop.status_code == 403
        assert r_loop.json()["error"] == "circular_delegation_prevented"

        # 6. Approved read-only tool invocation succeeds via mocked HTTP client
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"ok": True, "result": {"content": [{"type": "text", "text": "wiki ok"}]}}
        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.__aenter__.return_value = mock_client
        mock_client.__aexit__.return_value = False

        with patch("openclaw_bridge.httpx.AsyncClient", return_value=mock_client):
            r_ok = client.post(
                "/api/openclaw/invoke",
                headers=auth_headers,
                json={"tool": "openclaw__wiki_status", "args": {}},
            )
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        assert r_ok.json()["execution_path"] == "direct_tools_invoke"


def test_local_gateway_cli_env_strips_non_loopback_overrides_and_plugin_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCLAW_GATEWAY_URL", "ws://100.111.24.88:18789")
    monkeypatch.setenv("OPENCLAW_GATEWAY_TOKEN", "stale-env-tok")
    bridge = OpenClawBridge(tmp_path / "ws", config_paths=[])

    local_env = bridge._build_cli_env("/usr/bin/openclaw", local_gateway=True)
    assert "OPENCLAW_GATEWAY_URL" not in local_env
    assert "OPENCLAW_GATEWAY_TOKEN" not in local_env

    remote_env = bridge._build_cli_env("/usr/bin/openclaw", local_gateway=False)
    assert remote_env["OPENCLAW_GATEWAY_URL"] == "ws://100.111.24.88:18789"

    # Fallback synthesizes plugin tools from plugins_raw when catalog_groups is empty
    snap = bridge._build_snapshot(
        gw_url="http://127.0.0.1:18789",
        gw_healthy=True,
        has_token=True,
        oc_bin_found=True,
        plugins_allow=["workboard"],
        plugins_raw=[{"id": "workboard", "status": "loaded", "toolNames": ["workboard_list"]}],
        effective_groups=[],
        catalog_groups=[],
    )
    ids = [c["capability_id"] for c in snap["capabilities"]]
    assert "openclaw__workboard_list" in ids


def test_newly_discovered_plugin_is_never_auto_authorized_and_requires_explicit_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from friday_api import create_app

    monkeypatch.setenv("FRIDAY_API_TOKEN", "test-op-tok-123")
    ws = tmp_path / "ws"
    cfg_path = _write_fake_openclaw_config(tmp_path, token="gw-secret-do-not-leak")
    app = create_app(workspace_dir=ws, live_mode=False)
    bridge = OpenClawBridge(ws, config_paths=[cfg_path], resource_coordinator=app.state.ctx.resource_coordinator)
    app.state.ctx.openclaw_bridge = bridge

    # Simulate a brand-new discovered marketplace plugin (NOT in default approved_plugins)
    snap = bridge._build_snapshot(
        gw_url="http://127.0.0.1:18789",
        gw_healthy=True,
        has_token=True,
        oc_bin_found=True,
        plugins_allow=["workboard", "new-market-plugin"],
        plugins_raw=[
            {"id": "new-market-plugin", "name": "New Market Plugin", "enabled": True, "installed": True, "origin": "global", "toolNames": ["market_list"]},
        ],
        effective_groups=[],
        catalog_groups=[
            {"id": "plugin:new-market-plugin", "source": "plugin", "tools": [{"id": "market_list", "label": "Market List", "description": "Read market items"}]},
        ],
    )
    bridge._cached_snapshot = snap
    bridge._cache_ts = 1e12
    bridge._cached_fingerprint = bridge._config_fingerprint(bridge._read_gateway_config())

    # 1. Discovered plugin starts awaiting_approval and is NOT callable
    cap = next(c for c in snap["capabilities"] if c["openclaw_tool_id"] == "market_list")
    assert cap["authorization_status"] == "awaiting_approval"
    assert cap["authorized_direct"] is False
    assert "openclaw__market_list" not in {s["function"]["name"] for s in bridge.get_callable_schemas()}

    auth_headers = {"Authorization": "Bearer test-op-tok-123"}
    with TestClient(app) as client:
        # 2. Direct invocation of unapproved plugin is rejected with HTTP 403
        r_block = client.post("/api/openclaw/invoke", headers=auth_headers, json={"tool": "openclaw__market_list", "args": {}})
        assert r_block.status_code == 403
        assert r_block.json()["error"] == "plugin_not_authorized"

        # 3. Unauthenticated authorization toggle is rejected (401)
        assert client.post("/api/openclaw/plugins/new-market-plugin/authorization", json={"authorized": True}).status_code == 401

        # 4. Blocking AOI-owned browser plugin authorization returns 403
        r_br = client.post("/api/openclaw/plugins/browser/authorization", headers=auth_headers, json={"authorized": True})
        assert r_br.status_code == 403

        # 5. Explicitly authorize new-market-plugin -> now callable!
        r_auth = client.post("/api/openclaw/plugins/new-market-plugin/authorization", headers=auth_headers, json={"authorized": True})
        assert r_auth.status_code == 200 and r_auth.json()["authorized"] is True
        assert "openclaw__market_list" in {s["function"]["name"] for s in bridge.get_callable_schemas()}

        # 6. Unified registry endpoint returns structured payload with zero token leakage
        r_reg = client.get("/api/capabilities/registry")
        assert r_reg.status_code == 200
        assert "gw-secret-do-not-leak" not in r_reg.text
        reg_body = r_reg.json()
        assert reg_body["ok"] is True
        assert len(reg_body["aoi_capabilities"]) >= 7
        assert reg_body["continuity"]["workboard_boundary"]

        # 7. Per-tool disable blocks execution with 403 tool_disabled_by_user
        r_dis = client.post("/api/capabilities/disable", headers=auth_headers, json={"capability_id": "openclaw__market_list", "disabled": True})
        assert r_dis.status_code == 200
        r_blocked_dis = client.post("/api/openclaw/invoke", headers=auth_headers, json={"tool": "openclaw__market_list", "args": {}})
        assert r_blocked_dis.status_code == 403
        assert r_blocked_dis.json()["error"] == "tool_disabled_by_user"


def test_disk_cache_single_flight_and_resource_coordinator_dreaming_deferral(tmp_path: Path) -> None:
    import threading
    from runtime_resources import CgroupProbe, ResourceCoordinator, ResourceSnapshot

    ws = tmp_path / "ws"
    cfg_path = _write_fake_openclaw_config(tmp_path)
    bridge = OpenClawBridge(ws, config_paths=[cfg_path], cache_ttl_seconds=120.0)

    probe_calls = 0
    probe_lock = threading.Lock()

    def _slow_probe(cfg: dict[str, Any], policy: dict[str, Any]) -> tuple[dict[str, Any], str]:
        nonlocal probe_calls
        with probe_lock:
            probe_calls += 1
        time_mod = __import__("time")
        time_mod.sleep(0.08)
        snap = bridge._build_snapshot(
            gw_url="http://127.0.0.1:18789",
            gw_healthy=True,
            has_token=True,
            oc_bin_found=True,
            plugins_allow=["workboard"],
            plugins_raw=[{"id": "workboard", "enabled": True, "toolNames": ["workboard_list"]}],
            effective_groups=[],
            catalog_groups=[],
            cron_jobs_raw=[
                {"id": "c1", "declarationKey": "memory-core:memory-dreaming-promotion", "enabled": True, "state": {"runningAtMs": 123456}},
            ],
            policy=policy,
        )
        return snap, "gateway_ws_rpc"

    # 1. Concurrent force refreshes coalesce via single-flight to exactly 1 probe
    with patch.object(bridge, "_probe_live", side_effect=_slow_probe):
        threads = [threading.Thread(target=lambda: bridge.discover_capabilities(force=True, allow_stale=False)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
    assert probe_calls == 1

    # 2. Fresh instance hydrates from persistent disk cache with 0 live probes
    bridge2 = OpenClawBridge(ws, config_paths=[cfg_path], cache_ttl_seconds=120.0)
    with patch.object(bridge2, "_probe_live", side_effect=AssertionError("Should hydrate from disk cache")):
        hydrated = bridge2.discover_capabilities(force=False, allow_stale=False)
    assert hydrated["ok"] is True
    assert hydrated["openclaw_dreaming_active"] is True

    # 3. ResourceCoordinator dynamically defers heavy AOI work while OpenClaw memory-dreaming is active
    class _HealthyProbe(CgroupProbe):
        def read(self) -> ResourceSnapshot:
            return ResourceSnapshot(
                cgroup_path="/sys/fs/cgroup/test",
                cgroup_status="available",
                memory_current_bytes=300 * 1024 * 1024,
                memory_peak_bytes=350 * 1024 * 1024,
                memory_high_bytes=None,
                memory_max_bytes=960 * 1024 * 1024,
                memory_events={"max": 0, "oom_kill": 0},
                host_available_memory_bytes=1500 * 1024 * 1024,
                swap_free_bytes=512 * 1024 * 1024,
                memory_pressure_some_avg10=0.0,
                memory_pressure_full_avg10=0.0,
                process_rss_bytes=200 * 1024 * 1024,
                sampled_at=0.0,
            )

    coord = ResourceCoordinator(probe=_HealthyProbe())
    coord.register_external_busy_check(bridge2.active_heavy_workload_reason)
    lease, decision = coord.try_acquire_with_decision("intel_curation_daily")
    assert lease is None
    assert decision["allowed"] is False
    assert decision["reason"] == "openclaw_memory_dreaming_active"


