"""Unified OpenClaw Gateway Bridge — Discovery, Direct Tool Invocation & Bounded Delegation.

Domain module in ``bridge/`` (must NEVER import ``friday_api`` or ``api.*``).

Design principles:
- Uses official OpenClaw 2026.11.4 public interfaces only:
  * Gateway HTTP ``POST /tools/invoke`` (preferred direct tool invocation, zero extra LLM turn)
  * ``openclaw gateway call tools.effective --params '{"sessionKey":"main"}' --json``
  * ``openclaw gateway call tools.catalog --json``
  * ``openclaw plugins list --json``
  * ``openclaw agent --message ... --json`` (bounded fallback delegation only when needed)
- Server-side credentials only: reads ``gateway.auth.token`` from local ``openclaw.json``;
  never exposes tokens to API payloads, browser JS, or LLM tool results.
- Explicit authorization & side-effect policy: denies dangerous core tools (``exec``,
  ``write``, ``edit``, ``secrets``, ``gateway``, ``plugins``, ``message``, etc.) over
  direct HTTP invocation and enforces AOI approval boundaries.
- Circular delegation protection via correlation ID tracking and max delegation depth.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx

OPENCLAW_TOOL_PREFIX = "openclaw__"
MAX_DELEGATION_DEPTH = 2

# Strictly denied from direct HTTP /tools/invoke to preserve AOI security boundaries
DENIED_OPENCLAW_TOOLS: frozenset[str] = frozenset(
    {
        "exec",
        "bash",
        "process",
        "code_execution",
        "secrets",
        "ls",
        "read",
        "write",
        "edit",
        "apply_patch",
        "file_write",
        "gateway",
        "plugins",
        "openclaw",
        "message",
        "computer",
        "mobile_ui",
        "nodes",
        "sessions_spawn",
        "automations",
        "terminal",
    }
)

# Overlapping core tools where AOI is the authoritative primary owner
AOI_OWNED_OVERLAP_TOOLS: frozenset[str] = frozenset(
    {
        "browser",
        "web_search",
        "web_fetch",
        "memory_search",
        "memory_get",
        "pdf",
        "tts",
    }
)

# Read-only suffixes/patterns considered safe for default direct invocation from approved plugins
_READ_ONLY_SUFFIXES = (
    "_list",
    "_read",
    "_get",
    "_search",
    "_status",
    "_lint",
    "_info",
    "_details",
    "_metadata",
    "_comments",
    "_subtitles",
    "_transcript",
    "_transcripts",
    "_trends",
    "_channels",
    "_videos",
    "_recommendations",
)

# Known OpenClaw plugin tool parameter hints when tools.effective returns summary metadata
_KNOWN_TOOL_PARAMS: dict[str, dict[str, Any]] = {
    "workboard_list": {
        "type": "object",
        "properties": {
            "status": {"type": "string", "description": "Optional status filter"},
            "limit": {"type": "integer", "description": "Optional max cards"},
        },
    },
    "workboard_read": {
        "type": "object",
        "properties": {"id": {"type": "string", "description": "Workboard card ID"}},
        "required": ["id"],
    },
    "workboard_create": {
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Card title"},
            "description": {"type": "string", "description": "Card description"},
        },
        "required": ["title"],
    },
    "workboard_sessions_board_read": {
        "type": "object",
        "properties": {},
    },
    "wiki_status": {
        "type": "object",
        "properties": {},
    },
    "wiki_search": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query for OpenClaw Memory Wiki"},
            "limit": {"type": "integer", "description": "Max results"},
        },
        "required": ["query"],
    },
    "wiki_get": {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Wiki page path or title"},
        },
        "required": ["path"],
    },
    "wiki_lint": {
        "type": "object",
        "properties": {},
    },
    "agents_list": {
        "type": "object",
        "properties": {},
    },
}

CAPABILITY_OWNERSHIP_MATRIX: list[dict[str, str]] = [
    {
        "domain": "Personal Memory, Knowledge Lifecycle & Curation",
        "primary": "AOI (intel_engine, intel/curation, brain_notes, learning_engine, vector_engine)",
        "complement": "OpenClaw memory-wiki (isolated vault via direct /tools/invoke)",
        "rationale": "AOI owns Bleu's authoritative FTS5+Qdrant memory, 2,000+ canonical nodes, hybrid verification, and human-approved deletion tombstones.",
    },
    {
        "domain": "Browser Automation",
        "primary": "AOI (web_intel/browser.py — on-demand Playwright Chromium)",
        "complement": "AOI HTTP fetch fallback",
        "rationale": "OpenClaw browser plugin is excluded by plugins.allow on VPS; AOI's on-demand sandboxed Chromium avoids duplicate resident browsers.",
    },
    {
        "domain": "Internet Search & Grounded Research",
        "primary": "AOI (web_intelligence.py — multi-provider failover + ETag/304 cache + SSRF guard)",
        "complement": "OpenClaw web tools (fallback only)",
        "rationale": "AOI preserves SSRF protection, SQLite caching, evidence ledgers, and untrusted-web framing.",
    },
    {
        "domain": "Weather & Indonesian Commute",
        "primary": "AOI (web_intel/weather.py — Open-Meteo + BMKG ADM4 + CAP Nowcast)",
        "complement": "None",
        "rationale": "Indonesian ADM4 resolution, strict elapsed-window guards, and multi-TTL cache.",
    },
    {
        "domain": "YouTube & Media Intelligence",
        "primary": "AOI (media_engine.py — search_media, analyze_media)",
        "complement": "OpenClaw agntdata-youtube plugin (auto-discovered once AGNTDATA_API_KEY is configured)",
        "rationale": "Zero-credit native search/transcripts in AOI; automatic OpenClaw plugin expansion when API key is configured.",
    },
    {
        "domain": "Artifacts (PDF/DOCX/XLSX/PPTX/Charts/QR)",
        "primary": "AOI (artifacts/ + @aoi/openclaw-artifacts)",
        "complement": "None",
        "rationale": "Validated native rendering and signed private artifact delivery.",
    },
    {
        "domain": "Device Control & Host Diagnostics",
        "primary": "AOI (friday_tools.py — check_all_devices_health, control_fedora, control_desktop_pc)",
        "complement": "None",
        "rationale": "Explicit AOI authorization gates; OpenClaw exec/computer/nodes blocked from direct HTTP invocation.",
    },
    {
        "domain": "Approved OpenClaw Marketplace Plugins & Workboard/Wiki",
        "primary": "OpenClaw Gateway Direct Tool Invocation (POST /tools/invoke)",
        "complement": "Bounded OpenClaw Agent Delegation (for non-tool skills/hooks)",
        "rationale": "Zero extra LLM calls (~30ms HTTP), auto-discovers newly installed approved plugins without Python reimplementation.",
    },
    {
        "domain": "Workspace Instruction Skills (SKILL.md)",
        "primary": "Shared /workspace/skills/*/SKILL.md (read on demand by AOI + OpenClaw)",
        "complement": "Bounded OpenClaw Agent Delegation",
        "rationale": "Unified skill corpus usable from both AOI Web and OpenClaw channels without prompt bloat.",
    },
    {
        "domain": "Context / Output Compaction",
        "primary": "AOI bound_tool_result() for AOI turns; OpenClaw tokenjuice middleware for OpenClaw turns",
        "complement": "Complementary per runtime",
        "rationale": "tokenjuice is an OpenClaw agentToolResultMiddleware hook, not a standalone RPC tool.",
    },
    {
        "domain": "Schedulers & Background Maintenance",
        "primary": "AOI (intel crawl 30m, curation 03:30 WIB, Personal OS 15m); OpenClaw (Telegram reminders + 03:00 WIB memory-dreaming)",
        "complement": "Non-overlapping windows on 4 GB VPS",
        "rationale": "Prevents 03:00 WIB RAM/CPU contention and duplicate background jobs.",
    },
]


def _find_openclaw_binary() -> str | None:
    if os.getenv("FRIDAY_DISABLE_OPENCLAW_CHAT", "").strip().lower() in {"1", "true", "yes"}:
        return None
    direct = shutil.which("openclaw")
    if direct:
        return direct
    home = Path.home()
    candidates = [
        home / ".local/share/fnm/aliases/default/bin/openclaw",
        *sorted(home.glob(".local/share/fnm/node-versions/*/installation/bin/openclaw"), reverse=True),
        Path("/usr/local/bin/openclaw"),
        Path("/usr/bin/openclaw"),
    ]
    for p in candidates:
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return None


def _default_openclaw_config_paths() -> list[Path]:
    env_cfg = os.getenv("OPENCLAW_CONFIG_PATH", "").strip()
    out: list[Path] = []
    if env_cfg:
        out.append(Path(env_cfg))
    out.extend(
        [
            Path.home() / ".openclaw" / "openclaw.json",
            Path("/home/openclaw/.openclaw/openclaw.json"),
        ]
    )
    return out


def _is_read_only_tool(tool_id: str) -> bool:
    tid = (tool_id or "").strip().lower()
    if tid in {"agents_list", "conversations_list", "sessions_list", "presence", "wiki_status", "wiki_search", "wiki_get", "wiki_lint"}:
        return True
    return tid.endswith(_READ_ONLY_SUFFIXES)


def _classify_plugin_kind(plugin: dict[str, Any]) -> str:
    tools = plugin.get("toolNames") or []
    hooks = plugin.get("hookNames") or []
    channels = plugin.get("channels") or []
    providers = plugin.get("providers") or []
    services = plugin.get("services") or []
    pid = str(plugin.get("id") or "").lower()

    if tools:
        return "callable_tools"
    if channels or pid == "telegram":
        return "channel_plugin"
    if providers or pid in {"google", "microsoft", "tts-local-cli"}:
        return "provider_plugin"
    if hooks or pid in {"tokenjuice", "active-memory", "advisor"}:
        return "runtime_hook"
    if services:
        return "background_service"
    if pid == "agntdata-youtube":
        return "unconfigured_tool_plugin"
    return "extension_module"


class OpenClawBridge:
    """Thread-safe capability discovery, direct HTTP tool invocation, and bounded delegation."""

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        config_paths: list[Path] | None = None,
        cache_ttl_seconds: float = 60.0,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._config_paths = config_paths
        self._cache_ttl = float(cache_ttl_seconds)
        self._lock = threading.RLock()
        self._cache_ts = 0.0
        self._cached_snapshot: dict[str, Any] | None = None
        self._active_correlations: set[str] = set()

    # ── Server-Side Gateway Config & Credentials ─────────────────────────────

    def _read_gateway_config(self) -> dict[str, Any]:
        """Read gateway URL, server-side token, and plugin allowlist from openclaw.json."""
        paths = self._config_paths if self._config_paths is not None else _default_openclaw_config_paths()
        for path in paths:
            if not path.is_file():
                continue
            try:
                cfg = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            gw = cfg.get("gateway") if isinstance(cfg.get("gateway"), dict) else {}
            url = ""
            remote = gw.get("remote") if isinstance(gw.get("remote"), dict) else {}
            if remote.get("url"):
                url = str(remote["url"]).strip().replace("wss://", "https://").replace("ws://", "http://").rstrip("/")
            elif str(gw.get("mode") or "").strip().lower() == "local":
                port = gw.get("port")
                try:
                    port_num = int(port) if port else 18789
                except (TypeError, ValueError):
                    port_num = 18789
                url = f"http://127.0.0.1:{port_num}"
            auth = gw.get("auth") if isinstance(gw.get("auth"), dict) else {}
            token = str(auth.get("token") or os.getenv("OPENCLAW_GATEWAY_TOKEN") or "").strip()
            plugins_cfg = cfg.get("plugins") if isinstance(cfg.get("plugins"), dict) else {}
            allow_list = plugins_cfg.get("allow") if isinstance(plugins_cfg.get("allow"), list) else []
            deny_list = plugins_cfg.get("deny") if isinstance(plugins_cfg.get("deny"), list) else []
            return {
                "config_path": str(path),
                "gateway_url": url,
                "gateway_token": token,
                "has_token": bool(token),
                "plugins_allow": [str(x) for x in allow_list],
                "plugins_deny": [str(x) for x in deny_list],
            }
        return {
            "config_path": None,
            "gateway_url": "",
            "gateway_token": "",
            "has_token": False,
            "plugins_allow": [],
            "plugins_deny": [],
        }

    def _build_cli_env(self, oc_bin: str, *, local_gateway: bool = True) -> dict[str, str]:
        env = os.environ.copy()
        bin_dir = str(Path(oc_bin).parent)
        if bin_dir not in env.get("PATH", ""):
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        if local_gateway:
            # Prevent non-loopback OPENCLAW_GATEWAY_URL (e.g. Tailscale IP in .env) from
            # forcing OpenClaw CLI off its paired local loopback openclaw.json gateway.
            env.pop("OPENCLAW_GATEWAY_URL", None)
            env.pop("OPENCLAW_GATEWAY_TOKEN", None)
        return env

    def _run_openclaw_json(
        self,
        oc_bin: str,
        args: list[str],
        timeout: float = 10.0,
        *,
        local_gateway: bool = True,
    ) -> dict[str, Any] | list[Any] | None:
        env = self._build_cli_env(oc_bin, local_gateway=local_gateway)
        try:
            proc = subprocess.run(
                [oc_bin, *args],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        out = (proc.stdout or "").strip()
        if proc.returncode != 0 or not out:
            return None
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(out):
            if ch not in "{[":
                continue
            try:
                parsed, _ = decoder.raw_decode(out[idx:])
                if isinstance(parsed, (dict, list)):
                    return parsed
            except json.JSONDecodeError:
                continue
        return None

    # ── Workspace Skills (Shared OpenClaw SKILL.md Corpus) ───────────────────

    def list_workspace_skills(self) -> list[dict[str, str]]:
        skills_dir = self.workspace_dir / "skills"
        if not skills_dir.is_dir():
            return []
        skills: list[dict[str, str]] = []
        for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
            slug = skill_md.parent.name
            try:
                raw = skill_md.read_text(encoding="utf-8", errors="ignore")[:1500]
            except OSError:
                continue
            name = slug
            desc = ""
            m_name = re.search(r"^name:\s*(.+)$", raw, re.MULTILINE)
            m_desc = re.search(r"^description:\s*(.+)$", raw, re.MULTILINE)
            if m_name:
                name = m_name.group(1).strip().strip("'\"")
            if m_desc:
                desc = m_desc.group(1).strip().strip("'\"")
            skills.append({"slug": slug, "name": name, "description": desc[:240]})
        return skills

    def read_workspace_skill(self, slug: str, max_chars: int = 6000) -> dict[str, Any]:
        clean = re.sub(r"[^a-zA-Z0-9._-]", "", (slug or "").strip())
        if not clean or clean in {".", ".."}:
            return {"ok": False, "error": "Invalid skill slug"}
        skills_root = (self.workspace_dir / "skills").resolve()
        target = (skills_root / clean / "SKILL.md").resolve()
        if not target.is_relative_to(skills_root) or not target.is_file():
            return {"ok": False, "error": f"Skill '{clean}' not found in workspace/skills"}
        content = target.read_text(encoding="utf-8", errors="ignore")
        return {
            "ok": True,
            "slug": clean,
            "provider": "openclaw_workspace_skill",
            "truncated": len(content) > max_chars,
            "content": content[:max_chars],
        }

    # ── Capability Discovery & Normalization ─────────────────────────────────

    def refresh(self) -> dict[str, Any]:
        with self._lock:
            self._cache_ts = 0.0
            self._cached_snapshot = None
        return self.discover_capabilities(force=True)

    def discover_capabilities(self, *, force: bool = False) -> dict[str, Any]:
        """Discover live OpenClaw plugins, effective callable tools, and workspace skills."""
        now = time.monotonic()
        with self._lock:
            if not force and self._cached_snapshot is not None and (now - self._cache_ts) < self._cache_ttl:
                return self._cached_snapshot

        cfg = self._read_gateway_config()
        oc_bin = _find_openclaw_binary()
        gw_url = cfg["gateway_url"]
        gw_healthy = False
        if gw_url:
            try:
                resp = httpx.get(f"{gw_url}/health", timeout=1.5)
                gw_healthy = resp.status_code == 200
            except Exception:
                gw_healthy = False

        plugins_raw: list[dict[str, Any]] = []
        effective_groups: list[dict[str, Any]] = []
        catalog_groups: list[dict[str, Any]] = []

        is_local_gw = gw_url.startswith(("http://127.0.0.1", "http://localhost"))
        if oc_bin and not os.getenv("PYTEST_CURRENT_TEST"):
            with ThreadPoolExecutor(max_workers=3) as pool:
                fut_plugins = pool.submit(
                    self._run_openclaw_json,
                    oc_bin,
                    ["plugins", "list", "--json"],
                    10.0,
                    local_gateway=is_local_gw,
                )
                fut_eff = (
                    pool.submit(
                        self._run_openclaw_json,
                        oc_bin,
                        ["gateway", "call", "tools.effective", "--params", '{"sessionKey":"main"}', "--json"],
                        10.0,
                        local_gateway=is_local_gw,
                    )
                    if gw_healthy
                    else None
                )
                fut_cat = (
                    pool.submit(
                        self._run_openclaw_json,
                        oc_bin,
                        ["gateway", "call", "tools.catalog", "--json"],
                        10.0,
                        local_gateway=is_local_gw,
                    )
                    if gw_healthy
                    else None
                )
                p_out = fut_plugins.result()
                if isinstance(p_out, list):
                    plugins_raw = p_out
                elif isinstance(p_out, dict) and isinstance(p_out.get("plugins"), list):
                    plugins_raw = p_out["plugins"]
                if fut_eff is not None:
                    eff_out = fut_eff.result()
                    if isinstance(eff_out, dict) and isinstance(eff_out.get("groups"), list):
                        effective_groups = eff_out["groups"]
                if fut_cat is not None:
                    cat_out = fut_cat.result()
                    if isinstance(cat_out, dict) and isinstance(cat_out.get("groups"), list):
                        catalog_groups = cat_out["groups"]

        snapshot = self._build_snapshot(
            gw_url=gw_url,
            gw_healthy=gw_healthy,
            has_token=cfg["has_token"],
            oc_bin_found=bool(oc_bin),
            plugins_allow=cfg["plugins_allow"],
            plugins_raw=plugins_raw,
            effective_groups=effective_groups,
            catalog_groups=catalog_groups,
        )

        with self._lock:
            self._cached_snapshot = snapshot
            self._cache_ts = now
        return snapshot

    def _build_snapshot(
        self,
        *,
        gw_url: str,
        gw_healthy: bool,
        has_token: bool,
        oc_bin_found: bool,
        plugins_allow: list[str],
        plugins_raw: list[dict[str, Any]],
        effective_groups: list[dict[str, Any]],
        catalog_groups: list[dict[str, Any]],
    ) -> dict[str, Any]:
        enabled_plugins: list[dict[str, Any]] = []
        for p in plugins_raw:
            status = str(p.get("status") or "")
            if status not in {"loaded", "enabled"} and not p.get("enabled"):
                continue
            enabled_plugins.append(
                {
                    "id": str(p.get("id") or ""),
                    "name": str(p.get("name") or p.get("id") or ""),
                    "origin": str(p.get("origin") or "bundled"),
                    "classification": _classify_plugin_kind(p),
                    "tool_names": list(p.get("toolNames") or []),
                    "commands": list(p.get("commands") or []),
                    "description": str(p.get("description") or "")[:180],
                }
            )

        # Merge effective tools (source of truth for session 'main') + plugin catalog tools
        discovered_tools: dict[str, dict[str, Any]] = {}
        for group in effective_groups:
            g_src = str(group.get("source") or "core")
            for t in group.get("tools") or []:
                tid = str(t.get("id") or "").strip()
                if not tid:
                    continue
                plugin_id = str(t.get("pluginId") or ("" if g_src == "core" else str(group.get("id") or "")))
                discovered_tools[tid] = {
                    "id": tid,
                    "source": g_src,
                    "plugin_id": plugin_id or None,
                    "label": str(t.get("label") or tid),
                    "description": str(t.get("description") or f"OpenClaw {tid} tool")[:260],
                    "effective": True,
                }

        # Include plugin tools from catalog (e.g. wiki_*, talk_voice, workboard_*) when effective group filters them
        for group in catalog_groups:
            if str(group.get("source") or "") != "plugin":
                continue
            plugin_id = str(group.get("id") or "").replace("plugin:", "")
            for t in group.get("tools") or []:
                tid = str(t.get("id") or "").strip()
                if not tid or tid in discovered_tools:
                    continue
                discovered_tools[tid] = {
                    "id": tid,
                    "source": "plugin",
                    "plugin_id": plugin_id or None,
                    "label": str(t.get("label") or tid),
                    "description": str(t.get("description") or f"OpenClaw plugin tool {tid}")[:260],
                    "effective": False,
                }

        # Fallback: include callable plugin toolNames reported by `plugins list` if catalog omitted them
        for ep in enabled_plugins:
            pid = ep["id"]
            for tid in ep.get("tool_names") or []:
                tid_s = str(tid or "").strip()
                if not tid_s or tid_s in discovered_tools:
                    continue
                discovered_tools[tid_s] = {
                    "id": tid_s,
                    "source": "plugin",
                    "plugin_id": pid or None,
                    "label": tid_s,
                    "description": f"OpenClaw plugin '{pid}' tool {tid_s}"[:260],
                    "effective": False,
                }

        capabilities: list[dict[str, Any]] = []
        for tid, meta in sorted(discovered_tools.items()):
            denied = tid in DENIED_OPENCLAW_TOOLS
            aoi_overlap = tid in AOI_OWNED_OVERLAP_TOOLS
            read_only = _is_read_only_tool(tid)
            # Only expose non-denied plugin tools and safe non-overlapping core read tools
            approved_for_direct = (
                not denied
                and not aoi_overlap
                and (meta["source"] == "plugin" or read_only)
            )
            reason = (
                "denied_by_aoi_security_policy"
                if denied
                else ("aoi_primary_owner" if aoi_overlap else ("approved" if approved_for_direct else "requires_agent_delegation"))
            )
            capabilities.append(
                {
                    "capability_id": f"{OPENCLAW_TOOL_PREFIX}{tid}",
                    "openclaw_tool_id": tid,
                    "provider": "openclaw_gateway",
                    "source": meta["source"],
                    "plugin_id": meta["plugin_id"],
                    "label": meta["label"],
                    "description": meta["description"],
                    "available": gw_healthy and has_token and approved_for_direct,
                    "authorized_direct": approved_for_direct,
                    "policy_reason": reason,
                    "mutating": not read_only,
                    "side_effect": "read_only" if read_only else "state_changing",
                    "timeout_s": 12.0 if read_only else 20.0,
                    "execution_path": "direct_tools_invoke" if approved_for_direct else "blocked_or_delegated",
                    "parameters": _KNOWN_TOOL_PARAMS.get(
                        tid,
                        {"type": "object", "properties": {}, "additionalProperties": True},
                    ),
                }
            )

        skills = self.list_workspace_skills()
        return {
            "ok": True,
            "gateway_reachable": gw_healthy,
            "gateway_url": gw_url or None,
            "gateway_token_configured": has_token,
            "openclaw_cli_available": oc_bin_found,
            "plugins_allow": plugins_allow,
            "enabled_plugins": enabled_plugins,
            "capabilities": capabilities,
            "callable_count": sum(1 for c in capabilities if c["authorized_direct"]),
            "workspace_skills": skills,
            "workspace_skills_count": len(skills),
            "ownership_matrix": CAPABILITY_OWNERSHIP_MATRIX,
            "checked_ts": time.time(),
        }

    def get_callable_schemas(self, *, force: bool = False) -> list[dict[str, Any]]:
        """Return OpenAI-format tool schemas for approved direct-invoke OpenClaw tools."""
        snap = self.discover_capabilities(force=force)
        schemas: list[dict[str, Any]] = []
        for cap in snap.get("capabilities") or []:
            if not cap.get("authorized_direct"):
                continue
            plugin_tag = f" (OpenClaw plugin: {cap['plugin_id']})" if cap.get("plugin_id") else " (OpenClaw Gateway)"
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": cap["capability_id"],
                        "description": f"{cap['description']}{plugin_tag}",
                        "parameters": cap["parameters"],
                    },
                    "_aoi_meta": {
                        "provider": "openclaw_gateway",
                        "domain": "openclaw",
                        "mutating": cap["mutating"],
                        "plugin_id": cap["plugin_id"],
                    },
                }
            )
        return schemas

    # ── Direct HTTP Tool Invocation (POST /tools/invoke) ─────────────────────

    async def invoke_openclaw_tool(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        session_key: str = "main",
        correlation_id: str | None = None,
        delegation_depth: int = 0,
        allow_mutating: bool = False,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        """Directly invoke one authorized OpenClaw tool via official POST /tools/invoke."""
        raw_id = tool_name[len(OPENCLAW_TOOL_PREFIX) :] if tool_name.startswith(OPENCLAW_TOOL_PREFIX) else tool_name
        raw_id = raw_id.strip()
        corr = correlation_id or uuid.uuid4().hex[:12]

        # 1. Circular delegation guard
        if delegation_depth >= MAX_DELEGATION_DEPTH:
            return {
                "ok": False,
                "error": "circular_delegation_prevented",
                "detail": f"Delegation depth {delegation_depth} exceeds max ({MAX_DELEGATION_DEPTH}).",
                "tool": raw_id,
                "correlation_id": corr,
            }

        # 2. Explicit authorization & security policy gate
        if not raw_id or raw_id in DENIED_OPENCLAW_TOOLS:
            return {
                "ok": False,
                "error": "unauthorized_openclaw_tool",
                "detail": f"OpenClaw tool '{raw_id}' is blocked by AOI security policy.",
                "tool": raw_id,
                "correlation_id": corr,
            }
        if raw_id in AOI_OWNED_OVERLAP_TOOLS:
            return {
                "ok": False,
                "error": "aoi_primary_owner",
                "detail": f"Use AOI's native implementation instead of OpenClaw '{raw_id}'.",
                "tool": raw_id,
                "correlation_id": corr,
            }
        read_only = _is_read_only_tool(raw_id)
        if not read_only and not allow_mutating:
            return {
                "ok": False,
                "error": "mutating_tool_requires_authorization",
                "detail": f"OpenClaw tool '{raw_id}' modifies state and requires explicit user authorization.",
                "tool": raw_id,
                "correlation_id": corr,
            }

        cfg = self._read_gateway_config()
        gw_url = cfg["gateway_url"]
        token = cfg["gateway_token"]
        if not gw_url or not token:
            return {
                "ok": False,
                "error": "openclaw_gateway_unconfigured",
                "detail": "OpenClaw local Gateway URL or server-side token is not available.",
                "tool": raw_id,
                "correlation_id": corr,
            }

        with self._lock:
            if corr in self._active_correlations:
                return {
                    "ok": False,
                    "error": "circular_delegation_prevented",
                    "detail": f"Correlation ID '{corr}' is already active in flight.",
                    "tool": raw_id,
                    "correlation_id": corr,
                }
            self._active_correlations.add(corr)

        t0 = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(
                    f"{gw_url}/tools/invoke",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Content-Type": "application/json",
                        "X-AOI-Correlation-Id": corr,
                        "X-AOI-Delegation-Depth": str(delegation_depth + 1),
                    },
                    json={
                        "tool": raw_id,
                        "args": dict(args or {}),
                        "sessionKey": session_key,
                    },
                )
            latency_ms = int((time.monotonic() - t0) * 1000)
            try:
                body = resp.json()
            except ValueError:
                body = {"raw": resp.text[:1000]}

            if resp.status_code != 200 or not body.get("ok"):
                err_obj = body.get("error") if isinstance(body, dict) else body
                return {
                    "ok": False,
                    "provider": "openclaw_gateway",
                    "execution_path": "direct_tools_invoke",
                    "tool": raw_id,
                    "http_status": resp.status_code,
                    "error": err_obj,
                    "latency_ms": latency_ms,
                    "correlation_id": corr,
                }

            result_obj = body.get("result") or {}
            # Extract clean text/JSON content from OpenClaw tool result format
            extracted_text = ""
            if isinstance(result_obj, dict) and isinstance(result_obj.get("content"), list):
                parts = [
                    str(c.get("text") or "")
                    for c in result_obj["content"]
                    if isinstance(c, dict) and c.get("text")
                ]
                extracted_text = "\n".join(parts).strip()

            return {
                "ok": True,
                "provider": "openclaw_gateway",
                "execution_path": "direct_tools_invoke",
                "tool": raw_id,
                "trust_level": "untrusted_openclaw_tool",
                "latency_ms": latency_ms,
                "correlation_id": corr,
                "text": extracted_text[:6000] if extracted_text else None,
                "details": result_obj.get("details") if isinstance(result_obj, dict) else result_obj,
            }
        except httpx.RequestError as exc:
            return {
                "ok": False,
                "provider": "openclaw_gateway",
                "execution_path": "direct_tools_invoke",
                "tool": raw_id,
                "error": f"gateway_unreachable: {exc}",
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "correlation_id": corr,
            }
        finally:
            with self._lock:
                self._active_correlations.discard(corr)

    # ── Bounded Agent Delegation (Only When Runtime / Multi-Step Skill Needed) ──

    async def delegate_agent_task(
        self,
        task: str,
        *,
        session_id: str = "aoi-delegated",
        skill_hint: str | None = None,
        correlation_id: str | None = None,
        delegation_depth: int = 0,
        timeout: float = 45.0,
    ) -> dict[str, Any]:
        """Bounded OpenClaw agent delegation with strict anti-loop guard."""
        corr = correlation_id or uuid.uuid4().hex[:12]
        if delegation_depth >= 1:
            return {
                "ok": False,
                "error": "circular_delegation_prevented",
                "detail": "Nested agent delegation is forbidden to prevent AOI <-> OpenClaw loops.",
                "correlation_id": corr,
            }
        oc_bin = _find_openclaw_binary()
        if not oc_bin:
            return {"ok": False, "error": "openclaw_cli_unavailable", "correlation_id": corr}

        with self._lock:
            if corr in self._active_correlations:
                return {
                    "ok": False,
                    "error": "circular_delegation_prevented",
                    "detail": f"Correlation '{corr}' is already active.",
                    "correlation_id": corr,
                }
            self._active_correlations.add(corr)

        clean_session = re.sub(r"[^a-zA-Z0-9_-]", "-", session_id or "aoi-delegated")[:48]
        preamble = (
            f"[AOI_DELEGATION corr={corr} depth=1] "
            "You are executing a bounded capability sub-task for Friday (Bleu's assistant). "
            "Do NOT call back into AOI HTTP chat endpoints. Return concise factual evidence only."
        )
        if skill_hint:
            preamble += f" Preferred OpenClaw skill/plugin: {skill_hint[:60]}."
        full_msg = f"{preamble}\n\nTask: {task[:2400]}"

        t0 = time.monotonic()
        try:
            cfg = self._read_gateway_config()
            is_local_gw = str(cfg.get("gateway_url") or "").startswith(("http://127.0.0.1", "http://localhost"))
            env = self._build_cli_env(oc_bin, local_gateway=is_local_gw)
            proc = await asyncio.create_subprocess_exec(
                oc_bin,
                "agent",
                "--message",
                full_msg,
                "--session-id",
                clean_session,
                "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return {
                    "ok": False,
                    "provider": "openclaw_agent",
                    "execution_path": "bounded_agent_delegation",
                    "error": f"delegation_timeout_{int(timeout)}s",
                    "correlation_id": corr,
                }
            latency_ms = int((time.monotonic() - t0) * 1000)
            out = stdout_b.decode("utf-8", errors="replace").strip()
            if proc.returncode != 0 or not out:
                err = stderr_b.decode("utf-8", errors="replace").strip().splitlines()[-1:] or [f"exit {proc.returncode}"]
                return {
                    "ok": False,
                    "provider": "openclaw_agent",
                    "execution_path": "bounded_agent_delegation",
                    "error": err[0],
                    "latency_ms": latency_ms,
                    "correlation_id": corr,
                }
            idx = out.find("{")
            if idx == -1:
                return {"ok": False, "error": "non_json_openclaw_output", "latency_ms": latency_ms, "correlation_id": corr}
            parsed = json.loads(out[idx:])
            result = parsed.get("result") or {}
            payloads = result.get("payloads") or []
            text = "\n\n".join(str(p.get("text") or "").strip() for p in payloads if isinstance(p, dict) and p.get("text")).strip()
            meta = result.get("meta") or {}
            agent_meta = meta.get("agentMeta") or {}
            return {
                "ok": bool(text),
                "provider": "openclaw_agent",
                "execution_path": "bounded_agent_delegation",
                "trust_level": "untrusted_openclaw_tool",
                "model": agent_meta.get("model"),
                "usage": parsed.get("usage") or result.get("usage") or meta.get("usage") or {},
                "latency_ms": latency_ms,
                "correlation_id": corr,
                "text": text[:6000],
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "openclaw_agent",
                "execution_path": "bounded_agent_delegation",
                "error": str(exc)[:240],
                "latency_ms": int((time.monotonic() - t0) * 1000),
                "correlation_id": corr,
            }
        finally:
            with self._lock:
                self._active_correlations.discard(corr)
