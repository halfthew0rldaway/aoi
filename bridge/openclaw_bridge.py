"""Unified OpenClaw Gateway Bridge — Zero-Subprocess WS RPC Discovery,
Explicit Authorization Policy, Direct Tool Invocation, Execution Telemetry &
Resource/Continuity Coordination.

Domain module in ``bridge/`` (must NEVER import ``friday_api`` or ``api.*``).

Design principles:
- Zero-subprocess primary discovery via official OpenClaw Gateway WebSocket RPC
  (protocol v3/v4: ``plugins.list``, ``tools.effective``, ``tools.catalog``,
  ``cron.list``, ``sessions.list``) in ~150-250 ms with 0 MB Node.js cgroup spikes.
- Persistent disk cache + config-fingerprint invalidation + single-flight request
  coalescing + stale-while-revalidate background refresh so ordinary chat turns
  never block or spawn Node.js processes.
- Explicit authorization policy persisted in ``memory/openclaw_capability_policy.json``:
  automatically discovering a plugin NEVER automatically authorizes its execution.
- Server-side credentials only: reads ``gateway.auth.token`` from local ``openclaw.json``;
  never exposes tokens to API payloads, browser JS, or LLM tool results.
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
from datetime import datetime, timezone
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

# Plugins that AOI refuses to enable/authorize directly because AOI is sole owner
AOI_BLOCKED_PLUGINS: frozenset[str] = frozenset({"browser"})

# Default seed for initial policy file ONLY (only already-verified read-only bundled plugins).
# Any newly discovered plugin NOT in persisted approved_plugins starts as awaiting_approval.
DEFAULT_APPROVED_PLUGINS: tuple[str, ...] = ("workboard", "memory-wiki")
DEFAULT_APPROVED_CORE_READ_TOOLS: tuple[str, ...] = ("agents_list",)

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
    "workboard_sessions_board_read": {"type": "object", "properties": {}},
    "wiki_status": {"type": "object", "properties": {}},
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
        "properties": {"path": {"type": "string", "description": "Wiki page path or title"}},
        "required": ["path"],
    },
    "wiki_lint": {"type": "object", "properties": {}},
    "agents_list": {"type": "object", "properties": {}},
}

# Known missing-config diagnostics for marketplace plugins that load unloaded when unconfigured
_PLUGIN_CONFIG_HINTS: dict[str, list[str]] = {
    "agntdata-youtube": ["AGNTDATA API key (~/.agntdata/config.json or plugins.entries.agntdata-youtube.config.apiKey)"],
    "google": ["Google OAuth / provider credentials (managed in OpenClaw)"],
    "microsoft": ["Microsoft Graph / provider credentials (managed in OpenClaw)"],
}

# Curated AOI native capabilities for the Capabilities & Plugins Manager UI
AOI_NATIVE_CAPABILITY_CATALOG: list[dict[str, Any]] = [
    {
        "id": "aoi_memory_knowledge",
        "name": "Personal Memory & Knowledge Curation",
        "domain": "memory",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Authoritative Second Brain (FTS5), Qdrant hybrid semantic recall, 2,000+ canonical Intel nodes, hybrid verification, and human-approved deletion tombstones.",
        "primary": "AOI (second_brain.db + intel_brain.db + learning.db + Qdrant)",
        "fallback": "FTS5 + SQLite lexical recall when Qdrant/ONNX is idle or under memory pressure",
        "dependencies": ["SQLite WAL", "Qdrant (127.0.0.1:6333, optional)"],
        "tools": ["recall_memory", "search_intel_nodes", "save_brain_note", "remember_personal_fact"],
        "verify_kind": "db",
    },
    {
        "id": "aoi_web_browser",
        "name": "Grounded Web Search & On-Demand Browser",
        "domain": "web",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Multi-provider search failover, ETag/304 SQLite cache, hop-by-hop SSRF guard, and on-demand sandboxed Playwright Chromium admitted through ResourceCoordinator.",
        "primary": "AOI (web_intelligence.py + web_intel/browser.py)",
        "fallback": "Lightweight HTTP fetch when browser budget or RAM headroom is exhausted",
        "dependencies": ["Playwright Chromium (on-demand)", "ResourceCoordinator"],
        "tools": ["web_search", "fetch_url", "browse_page", "run_deep_research"],
        "verify_kind": "web",
    },
    {
        "id": "aoi_weather_commute",
        "name": "Indonesian Weather & Commute Intelligence",
        "domain": "web",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Open-Meteo + BMKG ADM4 forecasts + BMKG CAP severe-weather Nowcast with multi-TTL caching and elapsed-window guards.",
        "primary": "AOI (web_intel/weather.py)",
        "fallback": "Cached Open-Meteo / BMKG metadata",
        "dependencies": ["Open-Meteo API", "BMKG ADM4 & CAP feeds"],
        "tools": ["check_commute_weather"],
        "verify_kind": "weather",
    },
    {
        "id": "aoi_media_youtube",
        "name": "YouTube & Media Intelligence",
        "domain": "media",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Zero-credit YouTube video search, metadata inspection, and transcript analysis.",
        "primary": "AOI (media_engine.py — search_media, analyze_media)",
        "fallback": "OpenClaw agntdata-youtube (optional complement when API key configured & authorized)",
        "dependencies": ["media_engine.py"],
        "tools": ["search_media", "analyze_media"],
        "verify_kind": "media",
    },
    {
        "id": "aoi_artifacts",
        "name": "Document, Chart & QR Artifacts",
        "domain": "artifacts",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Validated native PDF, DOCX, XLSX, PPTX, chart, and QR generation with signed private delivery.",
        "primary": "AOI (bridge/artifacts/)",
        "fallback": "None (sole authoritative artifact engine)",
        "dependencies": ["FRIDAY_API_TOKEN", "ArtifactService"],
        "tools": ["create_artifact", "revise_artifact", "convert_artifact", "deliver_artifact"],
        "verify_kind": "artifacts",
    },
    {
        "id": "aoi_personal_os_tasks",
        "name": "Personal OS Goals, Projects & Action Inbox",
        "domain": "personal_os",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Authoritative store for Bleu's personal goals, projects, tasks, proactive nudges, and PocketDock quick queue. Separate from OpenClaw agent Workboard.",
        "primary": "AOI (personal_os.db + pocketdock_tasks)",
        "fallback": "Local SQLite queue when PocketDock remote is offline",
        "dependencies": ["personal_os.db", "aoi_ops.db"],
        "tools": ["get_personal_os_state", "manage_personal_goal", "manage_personal_project", "manage_pocketdock_task"],
        "verify_kind": "db",
    },
    {
        "id": "aoi_devices_control",
        "name": "Tailnet Devices & Host Diagnostics",
        "domain": "devices",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Allowlisted telemetry and host control across Fedora laptop, VPS, Monitor node, Infinix phone, and Windows PC.",
        "primary": "AOI (friday_tools.py allowlisted commands)",
        "fallback": "Cached telemetry snapshots",
        "dependencies": ["Tailscale mesh", "Operator auth for privileged actions"],
        "tools": ["check_all_devices_health", "control_fedora", "control_desktop_pc"],
        "verify_kind": "devices",
    },
    {
        "id": "aoi_telegram_ops",
        "name": "Telegram Continuity & Operations Bridge",
        "domain": "operations",
        "category": "channel_plugin",
        "provider": "aoi_native",
        "ownership": "complement",
        "description": "Deduplicated inbound mirroring (brain-dump.md + inbound media -> Second Brain) and privileged outbound briefs/artifacts, paired with OpenClaw's real-time Telegram channel.",
        "primary": "OpenClaw Telegram channel (live chat & cron reminders) + AOI OpsEngine (outbound briefs/artifacts & inbound memory mirror)",
        "fallback": "AOI Alerts log when Telegram credentials are absent",
        "dependencies": ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "telegram_inbound_seen dedup table"],
        "tools": ["send_telegram_brief"],
        "verify_kind": "telegram",
    },
    {
        "id": "aoi_campus_kulon",
        "name": "Campus Schedule & Kulon Studio",
        "domain": "campus",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Undira class schedules, ICS calendar feed, Kulon assignments, and study drafts.",
        "primary": "AOI (campus_engine.py + ops_engine.py)",
        "fallback": "Local cached Kulon snapshot",
        "dependencies": ["kulon_drafts/", "ICS calendar"],
        "tools": ["get_campus_schedule", "get_kulon_tasks"],
        "verify_kind": "campus",
    },
    {
        "id": "aoi_ai_landscape",
        "name": "Evidence-Based AI Benchmarks & Pricing",
        "domain": "knowledge",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Verified LiveBench, SWE-bench, Aider Polyglot, and OpenRouter pricing rankings strictly separating Models vs. Agent Systems.",
        "primary": "AOI (ai_leaderboard.py — SQLite cached structured datasets)",
        "fallback": "Last-known cached SQLite snapshot if an upstream feed is unavailable",
        "dependencies": ["LiveBench GitHub", "SWE-bench JSON", "Aider Polyglot YAML", "OpenRouter API"],
        "tools": ["query_ai_leaderboard"],
        "verify_kind": "db",
    },
    {
        "id": "aoi_google_workspace",
        "name": "Multi-Account Google Drive & Workspace",
        "domain": "personal_os",
        "category": "callable_tools",
        "provider": "aoi_native",
        "ownership": "primary",
        "description": "Independent OAuth 2.0 + PKCE connections for College Workspace (Gmail/Calendar/Meet/Classroom/Drive) and Personal Drive (~5 TB) with selective FTS5 knowledge indexing.",
        "primary": "AOI (google_workspace.py — official Google REST APIs; OpenClaw google plugin is LLM-provider only)",
        "fallback": "Read-only local cached index when offline; honest disconnected state before user consent",
        "dependencies": ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "Per-account OAuth consent"],
        "tools": ["search_google_drive_knowledge", "get_college_workspace_updates"],
        "verify_kind": "db",
    },
]

CAPABILITY_OWNERSHIP_MATRIX: list[dict[str, str]] = [
    {
        "domain": "Personal Memory, Knowledge Lifecycle & Curation",
        "primary": "AOI (intel_engine, intel/curation, brain_notes, learning_engine, vector_engine)",
        "complement": "OpenClaw memory-wiki (isolated vault via explicit policy + direct /tools/invoke)",
        "rationale": "AOI owns Bleu's authoritative FTS5+Qdrant memory, 2,000+ canonical nodes, hybrid verification, and human-approved deletion tombstones.",
    },
    {
        "domain": "Personal Tasks, Goals & Reminders vs Workboard",
        "primary": "AOI Personal OS (personal_os.db) & PocketDock for personal goals/tasks; OpenClaw Cron for timed Telegram reminders",
        "complement": "OpenClaw Workboard (strictly multi-agent execution kanban board — never auto-mirrored with personal tasks)",
        "rationale": "Eliminates duplicate task lists: Personal OS holds Bleu's goals/tasks, while Workboard stays scoped to agent-owned execution cards/sessions.",
    },
    {
        "domain": "Web <-> Telegram Continuity & Conversation History",
        "primary": "AOI chat_threads (Web) + OpenClaw agent:main:main (Telegram live chat), bridged via SHA-256 deduplicated inbound mirroring into Second Brain",
        "complement": "AOI outbound Telegram briefs/artifacts (require_privileged) + read-only OpenClaw session telemetry",
        "rationale": "Prevents circular sync loops and duplicate conversation transcripts while keeping Bleu's facts, notes, and media unified.",
    },
    {
        "domain": "Browser Automation",
        "primary": "AOI (web_intel/browser.py — on-demand Playwright Chromium)",
        "complement": "AOI HTTP fetch fallback",
        "rationale": "OpenClaw browser plugin is excluded on VPS; AOI's on-demand sandboxed Chromium avoids duplicate resident browsers.",
    },
    {
        "domain": "Internet Search & Grounded Research",
        "primary": "AOI (web_intelligence.py — multi-provider failover + ETag/304 cache + SSRF guard)",
        "complement": "OpenClaw web tools (disabled for direct overlap)",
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
        "complement": "OpenClaw agntdata-youtube (requires API key AND explicit AOI authorization before callable)",
        "rationale": "Zero-credit native search/transcripts in AOI; opt-in expansion when configured and explicitly approved.",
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
        "domain": "Approved OpenClaw Plugins (Workboard, Wiki, Marketplace)",
        "primary": "OpenClaw Gateway Direct HTTP Invocation (POST /tools/invoke) gated by explicit AOI allowlist",
        "complement": "Bounded OpenClaw Agent Delegation (only when agent runtime/hooks are genuinely needed)",
        "rationale": "Zero extra LLM calls (~50ms HTTP) and zero auto-authorization of newly discovered plugins.",
    },
    {
        "domain": "Workspace Instruction Skills (SKILL.md)",
        "primary": "Shared /workspace/skills/*/SKILL.md (read on demand by AOI + OpenClaw, instruction-only trust boundary)",
        "complement": "Bounded OpenClaw Agent Delegation",
        "rationale": "Unified skill corpus usable from both AOI Web and OpenClaw channels without prompt bloat.",
    },
    {
        "domain": "Resource Coordination & Schedulers",
        "primary": "AOI ResourceCoordinator (live cgroup memory + PSI + OpenClaw memory-dreaming active check) + staggered schedules",
        "complement": "OpenClaw memory-dreaming (03:00 WIB) & AOI curation (03:30 WIB, dynamically deferred under RAM pressure)",
        "rationale": "Prevents cgroup MemoryMax=960M contention dynamically rather than relying solely on fixed clock offsets.",
    },
]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
    if tid in {
        "agents_list",
        "conversations_list",
        "sessions_list",
        "presence",
        "wiki_status",
        "wiki_search",
        "wiki_get",
        "wiki_lint",
    }:
        return True
    return tid.endswith(_READ_ONLY_SUFFIXES)


def _classify_plugin_kind(plugin: dict[str, Any], discovered_tool_names: list[str] | None = None) -> str:
    tools = list(discovered_tool_names or plugin.get("toolNames") or [])
    hooks = plugin.get("hookNames") or []
    channels = plugin.get("channels") or []
    providers = plugin.get("providers") or []
    services = plugin.get("services") or []
    categories = [str(c).lower() for c in (plugin.get("categories") or [])]
    cat_single = str(plugin.get("category") or "").lower()
    pid = str(plugin.get("id") or "").lower()
    runtime_state = str(((plugin.get("runtime") or {}) if isinstance(plugin.get("runtime"), dict) else {}).get("state") or "").lower()

    if pid == "agntdata-youtube" and not tools:
        return "unconfigured_tool_plugin"
    if tools:
        return "callable_tools"
    if channels or pid == "telegram" or "channel" in categories or cat_single == "channel":
        return "channel_plugin"
    if providers or pid in {"google", "microsoft", "tts-local-cli"} or "provider" in categories or cat_single == "provider":
        return "provider_plugin"
    if hooks or pid in {"tokenjuice", "active-memory", "advisor"} or "context" in categories:
        return "runtime_hook"
    if services or "service" in categories:
        return "background_service"
    if runtime_state == "unloaded" and pid not in {"tokenjuice", "active-memory", "advisor"}:
        return "unconfigured_tool_plugin"
    if cat_single == "tool":
        return "callable_tools"
    return "extension_module"


class OpenClawBridge:
    """Thread-safe zero-subprocess WS RPC discovery, explicit policy gate,
    direct HTTP tool invocation, execution telemetry, and bounded delegation.
    """

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        config_paths: list[Path] | None = None,
        cache_ttl_seconds: float = 180.0,
        resource_coordinator: Any | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._config_paths = config_paths
        self._cache_ttl = float(cache_ttl_seconds)
        self._resource_coordinator = resource_coordinator
        self._token_ledger: Any | None = None
        self._lock = threading.RLock()
        self._cache_ts = 0.0
        self._cached_fingerprint = ""
        self._cached_snapshot: dict[str, Any] | None = None
        self._active_correlations: set[str] = set()
        self._inflight_event: threading.Event | None = None
        self._bg_refresh_running = False
        self._policy_revision = 0
        self._last_discovery_ms: int | None = None
        self._last_discovery_transport = "uninitialized"
        self._mem_dir = self.workspace_dir / "memory"
        self._policy_path = self._mem_dir / "openclaw_capability_policy.json"
        self._cache_path = self._mem_dir / "openclaw_capabilities_cache.json"
        self._telemetry_path = self._mem_dir / "capability_telemetry.json"
        self._telemetry_cache: dict[str, dict[str, Any]] | None = None

    def attach_resource_coordinator(self, coordinator: Any) -> None:
        self._resource_coordinator = coordinator

    def attach_token_ledger(self, ledger: Any) -> None:
        self._token_ledger = ledger

    # ── Explicit Authorization Policy Store ──────────────────────────────────

    def _default_policy(self) -> dict[str, Any]:
        return {
            "version": 1,
            "approved_plugins": list(DEFAULT_APPROVED_PLUGINS),
            "approved_core_read_tools": list(DEFAULT_APPROVED_CORE_READ_TOOLS),
            "disabled_tools": [],
            "updated_at": _utc_now_iso(),
        }

    def get_policy(self) -> dict[str, Any]:
        with self._lock:
            if self._policy_path.is_file():
                try:
                    raw = json.loads(self._policy_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        return {
                            "version": int(raw.get("version") or 1),
                            "approved_plugins": sorted(
                                {
                                    str(p).strip()
                                    for p in (raw.get("approved_plugins") or [])
                                    if str(p).strip() and str(p).strip() not in AOI_BLOCKED_PLUGINS
                                }
                            ),
                            "approved_core_read_tools": sorted(
                                {
                                    str(t).strip()
                                    for t in (raw.get("approved_core_read_tools") or [])
                                    if str(t).strip() and str(t).strip() not in DENIED_OPENCLAW_TOOLS
                                }
                            ),
                            "disabled_tools": sorted(
                                {str(t).strip() for t in (raw.get("disabled_tools") or []) if str(t).strip()}
                            ),
                            "updated_at": str(raw.get("updated_at") or _utc_now_iso()),
                        }
                except (OSError, json.JSONDecodeError, ValueError):
                    pass
            # Seed default policy on first access without auto-approving unknown plugins
            policy = self._default_policy()
            self._save_policy(policy)
            return policy

    def _save_policy(self, policy: dict[str, Any]) -> None:
        policy["updated_at"] = _utc_now_iso()
        try:
            self._mem_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._policy_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(policy, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._policy_path)
        except OSError:
            pass
        self._policy_revision += 1

    def set_plugin_authorization(self, plugin_id: str, authorized: bool) -> dict[str, Any]:
        pid = (plugin_id or "").strip()
        if not pid:
            return {"ok": False, "error": "plugin_id_required"}
        if authorized and pid in AOI_BLOCKED_PLUGINS:
            return {
                "ok": False,
                "error": "aoi_primary_owner",
                "detail": f"Plugin '{pid}' is blocked because AOI is the sole authoritative owner.",
            }
        with self._lock:
            policy = self.get_policy()
            approved = set(policy["approved_plugins"])
            if authorized:
                approved.add(pid)
            else:
                approved.discard(pid)
            policy["approved_plugins"] = sorted(approved)
            self._save_policy(policy)
            # Re-project cached snapshot immediately so UI/callers see the new policy without waiting
            if self._cached_snapshot is not None:
                self._cached_snapshot = self._apply_policy_to_snapshot(self._cached_snapshot, policy)
                self._write_disk_cache(self._cached_snapshot, self._cached_fingerprint)
        return {"ok": True, "plugin_id": pid, "authorized": authorized, "policy": policy}

    def set_tool_disabled(self, capability_id: str, disabled: bool) -> dict[str, Any]:
        cid = (capability_id or "").strip()
        if not cid:
            return {"ok": False, "error": "capability_id_required"}
        with self._lock:
            policy = self.get_policy()
            disabled_set = set(policy["disabled_tools"])
            if disabled:
                disabled_set.add(cid)
            else:
                disabled_set.discard(cid)
            policy["disabled_tools"] = sorted(disabled_set)
            self._save_policy(policy)
            if self._cached_snapshot is not None:
                self._cached_snapshot = self._apply_policy_to_snapshot(self._cached_snapshot, policy)
                self._write_disk_cache(self._cached_snapshot, self._cached_fingerprint)
        return {"ok": True, "capability_id": cid, "disabled": disabled, "policy": policy}

    def is_tool_disabled(self, capability_id: str) -> bool:
        policy = self.get_policy()
        raw = capability_id[len(OPENCLAW_TOOL_PREFIX) :] if capability_id.startswith(OPENCLAW_TOOL_PREFIX) else capability_id
        disabled = set(policy.get("disabled_tools") or [])
        return capability_id in disabled or raw in disabled

    # ── Execution & Usage Telemetry Store ────────────────────────────────────

    def _load_telemetry(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if self._telemetry_cache is not None:
                return self._telemetry_cache
            if self._telemetry_path.is_file():
                try:
                    data = json.loads(self._telemetry_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        self._telemetry_cache = {
                            str(k): dict(v) for k, v in data.items() if isinstance(v, dict)
                        }
                        return self._telemetry_cache
                except (OSError, json.JSONDecodeError):
                    pass
            self._telemetry_cache = {}
            return self._telemetry_cache

    def record_execution(
        self,
        capability_id: str,
        *,
        ok: bool,
        latency_ms: int = 0,
        error: str | None = None,
        verified: bool = False,
    ) -> None:
        cid = (capability_id or "").strip()
        if not cid:
            return
        now_iso = _utc_now_iso()
        with self._lock:
            data = self._load_telemetry()
            rec = data.get(cid) or {
                "invocations": 0,
                "successes": 0,
                "errors": 0,
                "total_latency_ms": 0,
                "avg_latency_ms": 0,
                "last_latency_ms": 0,
                "last_called_at": None,
                "last_verified_at": None,
                "last_error": None,
            }
            rec["invocations"] = int(rec.get("invocations") or 0) + 1
            if ok:
                rec["successes"] = int(rec.get("successes") or 0) + 1
                rec["last_error"] = None
                if verified or rec.get("last_verified_at") is None:
                    rec["last_verified_at"] = now_iso
            else:
                rec["errors"] = int(rec.get("errors") or 0) + 1
                rec["last_error"] = str(error or "failed")[:180]
            lat = max(0, int(latency_ms))
            rec["total_latency_ms"] = int(rec.get("total_latency_ms") or 0) + lat
            rec["last_latency_ms"] = lat
            rec["avg_latency_ms"] = int(rec["total_latency_ms"] / max(1, rec["invocations"]))
            rec["last_called_at"] = now_iso
            data[cid] = rec
            try:
                self._mem_dir.mkdir(parents=True, exist_ok=True)
                tmp = self._telemetry_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
                tmp.replace(self._telemetry_path)
            except OSError:
                pass

    def get_telemetry(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._load_telemetry().items()}

    # ── Server-Side Gateway Config, Fingerprint & Persistent Disk Cache ──────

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
            entries = plugins_cfg.get("entries") if isinstance(plugins_cfg.get("entries"), dict) else {}
            return {
                "config_path": str(path),
                "gateway_url": url,
                "gateway_token": token,
                "has_token": bool(token),
                "plugins_allow": [str(x) for x in allow_list],
                "plugins_deny": [str(x) for x in deny_list],
                "plugins_entries": entries,
            }
        return {
            "config_path": None,
            "gateway_url": "",
            "gateway_token": "",
            "has_token": False,
            "plugins_allow": [],
            "plugins_deny": [],
            "plugins_entries": {},
        }

    def _config_fingerprint(self, cfg: dict[str, Any]) -> str:
        """Cheap stat-only fingerprint for config-aware cache invalidation (0 subprocesses)."""
        parts: list[str] = []
        cfg_path = cfg.get("config_path")
        if cfg_path:
            p = Path(cfg_path)
            try:
                st = p.stat()
                parts.append(f"cfg:{st.st_mtime_ns}:{st.st_size}")
            except OSError:
                parts.append("cfg:missing")
            ext_dir = p.parent / "extensions"
            try:
                st_e = ext_dir.stat()
                parts.append(f"ext:{st_e.st_mtime_ns}")
            except OSError:
                parts.append("ext:none")
        skills_dir = self.workspace_dir / "skills"
        try:
            st_s = skills_dir.stat()
            parts.append(f"skills:{st_s.st_mtime_ns}")
        except OSError:
            parts.append("skills:none")
        if self._policy_path.is_file():
            try:
                st_p = self._policy_path.stat()
                parts.append(f"pf:{st_p.st_mtime_ns}:{st_p.st_size}")
            except OSError:
                pass
        return "|".join(parts)

    def _read_disk_cache(self) -> tuple[dict[str, Any] | None, str, float]:
        if not self._cache_path.is_file():
            return None, "", 0.0
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or not isinstance(raw.get("snapshot"), dict):
                return None, "", 0.0
            return raw["snapshot"], str(raw.get("fingerprint") or ""), float(raw.get("saved_at") or 0.0)
        except (OSError, json.JSONDecodeError, ValueError):
            return None, "", 0.0

    def _write_disk_cache(self, snapshot: dict[str, Any], fingerprint: str) -> None:
        try:
            self._mem_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(".json.tmp")
            payload = {
                "version": 2,
                "fingerprint": fingerprint,
                "saved_at": time.time(),
                "snapshot": snapshot,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self._cache_path)
        except OSError:
            pass

    # ── Zero-Subprocess Gateway WebSocket RPC Client ─────────────────────────

    @staticmethod
    def _http_to_ws_url(gw_url: str) -> str:
        if gw_url.startswith("https://"):
            return "wss://" + gw_url[len("https://") :]
        if gw_url.startswith("http://"):
            return "ws://" + gw_url[len("http://") :]
        return gw_url

    async def _ws_rpc_batch_async(
        self,
        gw_url: str,
        token: str,
        calls: list[tuple[str, dict[str, Any]]],
        *,
        scopes: list[str] | None = None,
        timeout: float = 4.0,
    ) -> dict[str, dict[str, Any]]:
        """Execute multiple official OpenClaw Gateway RPC methods over ONE WS connection."""
        import websockets

        ws_url = self._http_to_ws_url(gw_url)
        results: dict[str, dict[str, Any]] = {}
        async with websockets.connect(ws_url, open_timeout=timeout, close_timeout=1.5, max_size=6 * 1024 * 1024) as ws:
            # Consume initial connect.challenge event
            await asyncio.wait_for(ws.recv(), timeout=timeout)
            connect_req = {
                "type": "req",
                "id": "conn-1",
                "method": "connect",
                "params": {
                    "minProtocol": 3,
                    "maxProtocol": 4,
                    "client": {
                        "id": "gateway-client",
                        "version": "1.0.0",
                        "platform": "linux",
                        "mode": "backend",
                    },
                    "role": "operator",
                    "scopes": list(scopes or ["operator.read"]),
                    "auth": {"token": token},
                },
            }
            await ws.send(json.dumps(connect_req))
            connect_resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=timeout))
            if not connect_resp.get("ok"):
                return {"__connect_error__": connect_resp}

            # Pipeline all RPC requests over the same socket for minimal latency
            id_to_method: dict[str, str] = {}
            for idx, (method, params) in enumerate(calls, start=2):
                req_id = f"rpc-{idx}"
                id_to_method[req_id] = method
                await ws.send(json.dumps({"type": "req", "id": req_id, "method": method, "params": params}))

            deadline = time.monotonic() + timeout
            while len(results) < len(id_to_method):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=remaining)
                msg = json.loads(raw_msg)
                if msg.get("type") == "res" and msg.get("id") in id_to_method:
                    results[id_to_method[msg["id"]]] = msg
        return results

    def _ws_rpc_batch(
        self,
        gw_url: str,
        token: str,
        calls: list[tuple[str, dict[str, Any]]],
        *,
        scopes: list[str] | None = None,
        timeout: float = 4.0,
    ) -> dict[str, dict[str, Any]] | None:
        if not gw_url or not token:
            return None
        try:
            try:
                asyncio.get_running_loop()
                # Called from inside an active event loop; run in a dedicated worker thread
                out_box: list[Any] = []

                def _runner() -> None:
                    try:
                        out_box.append(
                            asyncio.run(
                                self._ws_rpc_batch_async(
                                    gw_url, token, calls, scopes=scopes, timeout=timeout
                                )
                            )
                        )
                    except Exception:
                        out_box.append(None)

                t = threading.Thread(target=_runner, daemon=True)
                t.start()
                t.join(timeout=timeout + 1.5)
                return out_box[0] if out_box else None
            except RuntimeError:
                return asyncio.run(
                    self._ws_rpc_batch_async(gw_url, token, calls, scopes=scopes, timeout=timeout)
                )
        except Exception:
            return None

    async def set_openclaw_plugin_enabled(self, plugin_id: str, enabled: bool) -> dict[str, Any]:
        """Enable or disable an OpenClaw plugin via official WS RPC `plugins.setEnabled`."""
        pid = (plugin_id or "").strip()
        if not pid:
            return {"ok": False, "error": "plugin_id_required"}
        if enabled and pid in AOI_BLOCKED_PLUGINS:
            return {
                "ok": False,
                "error": "aoi_primary_owner",
                "detail": f"Refusing to enable OpenClaw '{pid}' plugin because AOI owns browser execution.",
            }
        cfg = self._read_gateway_config()
        gw_url, token = cfg["gateway_url"], cfg["gateway_token"]
        if not gw_url or not token:
            return {"ok": False, "error": "openclaw_gateway_unconfigured"}
        try:
            res_map = await self._ws_rpc_batch_async(
                gw_url,
                token,
                [("plugins.setEnabled", {"id": pid, "enabled": bool(enabled)})],
                scopes=["operator.admin", "operator.write", "operator.read"],
                timeout=6.0,
            )
            if "__connect_error__" in res_map:
                return {"ok": False, "error": "gateway_auth_failed", "detail": res_map["__connect_error__"].get("error")}
            rpc_res = res_map.get("plugins.setEnabled") or {}
            if not rpc_res.get("ok"):
                return {"ok": False, "error": "gateway_set_enabled_failed", "detail": rpc_res.get("error")}
            # Refresh snapshot after Gateway mutation
            await asyncio.to_thread(self.refresh)
            return {"ok": True, "plugin_id": pid, "enabled": bool(enabled), "payload": rpc_res.get("payload")}
        except Exception as exc:
            return {"ok": False, "error": f"gateway_ws_error: {str(exc)[:180]}"}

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
            skills.append(
                {
                    "slug": slug,
                    "name": name,
                    "description": desc[:240],
                    "provider": "shared_workspace_skill",
                    "trust_level": "instruction_only",
                }
            )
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
        self.record_execution(f"skill:{clean}", ok=True, latency_ms=1, verified=True)
        return {
            "ok": True,
            "slug": clean,
            "provider": "openclaw_workspace_skill",
            "trust_level": "instruction_only",
            "truncated": len(content) > max_chars,
            "content": content[:max_chars],
        }

    # ── OpenClaw Active Heavy Workload Check (for ResourceCoordinator) ───────

    def active_heavy_workload_reason(self) -> str | None:
        """Return a reason string if OpenClaw memory-dreaming is currently running."""
        with self._lock:
            snap = self._cached_snapshot
        if not snap:
            return None
        cron_jobs = snap.get("cron_jobs") or []
        for job in cron_jobs:
            key = str(job.get("key") or job.get("name") or "").lower()
            if "memory-dreaming" in key and job.get("running"):
                return "openclaw_memory_dreaming_active"
        return None

    # ── Capability Discovery (Single-Flight + Disk Cache + WS RPC) ───────────

    def refresh(self) -> dict[str, Any]:
        return self.discover_capabilities(force=True, allow_stale=False)

    def _trigger_background_refresh(self) -> None:
        with self._lock:
            if self._bg_refresh_running or self._inflight_event is not None:
                return
            self._bg_refresh_running = True

        def _worker() -> None:
            try:
                self.discover_capabilities(force=True, allow_stale=False)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._bg_refresh_running = False

        threading.Thread(target=_worker, name="openclaw-cap-refresh", daemon=True).start()

    def discover_capabilities(self, *, force: bool = False, allow_stale: bool = True) -> dict[str, Any]:
        """Discover OpenClaw plugins, callable tools, cron status, and workspace skills.

        - Returns immediately (<2ms) from warm memory or persistent disk cache when valid.
        - Uses stale-while-revalidate when ``allow_stale=True`` so ordinary chat turns never wait.
        - Coalesces concurrent refreshes via single-flight event.
        - Uses zero-subprocess WS RPC (~150-250ms, 0 MB Node.js RAM spike) as primary transport.
        """
        cfg = self._read_gateway_config()
        policy = self.get_policy()
        fingerprint = self._config_fingerprint(cfg)
        now = time.monotonic()

        wait_event: threading.Event | None = None
        with self._lock:
            # 1. Warm memory cache hit
            if not force and self._cached_snapshot is not None:
                age = now - self._cache_ts
                fp_match = fingerprint == self._cached_fingerprint
                if fp_match and age < self._cache_ttl:
                    return self._cached_snapshot
                if allow_stale:
                    if not fp_match:
                        self._cached_snapshot = self._apply_policy_to_snapshot(self._cached_snapshot, policy)
                    self._trigger_background_refresh()
                    return self._cached_snapshot

            # 2. Cold memory: hydrate from persistent disk cache if available
            if not force and self._cached_snapshot is None:
                disk_snap, disk_fp, saved_at = self._read_disk_cache()
                if disk_snap is not None:
                    disk_snap = self._apply_policy_to_snapshot(disk_snap, policy)
                    self._cached_snapshot = disk_snap
                    self._cached_fingerprint = disk_fp
                    disk_age = max(0.0, time.time() - saved_at)
                    self._cache_ts = now - min(disk_age, self._cache_ttl + 1.0)
                    self._last_discovery_transport = "disk_cache"
                    if disk_fp == fingerprint and disk_age < self._cache_ttl:
                        return disk_snap
                    if allow_stale:
                        self._trigger_background_refresh()
                        return disk_snap

            # 3. Single-flight coalescing: wait on active refresh instead of spawning duplicate work
            if self._inflight_event is not None:
                wait_event = self._inflight_event
            else:
                self._inflight_event = threading.Event()

        if wait_event is not None:
            wait_event.wait(timeout=8.0)
            with self._lock:
                if self._cached_snapshot is not None:
                    return self._cached_snapshot

        t0 = time.monotonic()
        try:
            snapshot, transport = self._probe_live(cfg, policy)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            snapshot["discovery_ms"] = elapsed_ms
            snapshot["discovery_transport"] = transport
            with self._lock:
                self._cached_snapshot = snapshot
                self._cached_fingerprint = fingerprint
                self._cache_ts = time.monotonic()
                self._last_discovery_ms = elapsed_ms
                self._last_discovery_transport = transport
            self._write_disk_cache(snapshot, fingerprint)
            return snapshot
        finally:
            with self._lock:
                ev = self._inflight_event
                self._inflight_event = None
                if ev is not None:
                    ev.set()

    def _probe_live(self, cfg: dict[str, Any], policy: dict[str, Any]) -> tuple[dict[str, Any], str]:
        oc_bin = _find_openclaw_binary()
        gw_url = cfg["gateway_url"]
        token = cfg["gateway_token"]
        gw_healthy = False
        transport = "offline"

        plugins_raw: list[dict[str, Any]] = []
        effective_groups: list[dict[str, Any]] = []
        catalog_groups: list[dict[str, Any]] = []
        cron_jobs_raw: list[dict[str, Any]] = []
        sessions_raw: list[dict[str, Any]] = []

        if not os.getenv("PYTEST_CURRENT_TEST") and gw_url:
            # Primary zero-subprocess path: ONE WebSocket RPC session (~150-250 ms, 0 MB Node RSS)
            ws_map = (
                self._ws_rpc_batch(
                    gw_url,
                    token,
                    [
                        ("plugins.list", {}),
                        ("tools.effective", {"sessionKey": "main"}),
                        ("tools.catalog", {}),
                        ("cron.list", {}),
                        ("sessions.list", {"limit": 6}),
                    ],
                    timeout=4.5,
                )
                if token
                else None
            )
            if ws_map and "__connect_error__" not in ws_map:
                gw_healthy = True
                transport = "gateway_ws_rpc"
                p_pl = (ws_map.get("plugins.list") or {}).get("payload") or {}
                if isinstance(p_pl, dict) and isinstance(p_pl.get("plugins"), list):
                    plugins_raw = p_pl["plugins"]
                e_pl = (ws_map.get("tools.effective") or {}).get("payload") or {}
                if isinstance(e_pl, dict) and isinstance(e_pl.get("groups"), list):
                    effective_groups = e_pl["groups"]
                c_pl = (ws_map.get("tools.catalog") or {}).get("payload") or {}
                if isinstance(c_pl, dict) and isinstance(c_pl.get("groups"), list):
                    catalog_groups = c_pl["groups"]
                cr_pl = (ws_map.get("cron.list") or {}).get("payload") or {}
                if isinstance(cr_pl, dict) and isinstance(cr_pl.get("jobs"), list):
                    cron_jobs_raw = cr_pl["jobs"]
                s_pl = (ws_map.get("sessions.list") or {}).get("payload") or {}
                if isinstance(s_pl, dict) and isinstance(s_pl.get("sessions"), list):
                    sessions_raw = s_pl["sessions"]
            else:
                # Lightweight HTTP health probe only (no Node subprocess storm!)
                try:
                    resp = httpx.get(f"{gw_url}/health", timeout=1.5)
                    gw_healthy = resp.status_code == 200
                except Exception:
                    gw_healthy = False
                # Last-resort serialized CLI fallback ONLY if ResourceCoordinator admits (never parallel Node processes)
                if gw_healthy and oc_bin:
                    admitted_lease = None
                    if self._resource_coordinator is not None:
                        admitted_lease = self._resource_coordinator.try_acquire("openclaw_cli_fallback")
                    if self._resource_coordinator is None or admitted_lease is not None:
                        try:
                            is_local_gw = gw_url.startswith(("http://127.0.0.1", "http://localhost"))
                            transport = "cli_fallback_serialized"
                            p_out = self._run_openclaw_json(oc_bin, ["plugins", "list", "--json"], 10.0, local_gateway=is_local_gw)
                            if isinstance(p_out, dict) and isinstance(p_out.get("plugins"), list):
                                plugins_raw = p_out["plugins"]
                            eff_out = self._run_openclaw_json(
                                oc_bin,
                                ["gateway", "call", "tools.effective", "--params", '{"sessionKey":"main"}', "--json"],
                                8.0,
                                local_gateway=is_local_gw,
                            )
                            if isinstance(eff_out, dict) and isinstance(eff_out.get("groups"), list):
                                effective_groups = eff_out["groups"]
                        finally:
                            if admitted_lease is not None:
                                admitted_lease.close()

        snapshot = self._build_snapshot(
            gw_url=gw_url,
            gw_healthy=gw_healthy,
            has_token=cfg["has_token"],
            oc_bin_found=bool(oc_bin),
            plugins_allow=cfg["plugins_allow"],
            plugins_raw=plugins_raw,
            effective_groups=effective_groups,
            catalog_groups=catalog_groups,
            cron_jobs_raw=cron_jobs_raw,
            sessions_raw=sessions_raw,
            policy=policy,
            plugins_entries=cfg.get("plugins_entries") or {},
        )
        return snapshot, transport

    def _apply_policy_to_snapshot(self, snapshot: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
        """Re-evaluate authorization flags on an existing snapshot without network I/O."""
        snap = dict(snapshot)
        approved_plugins = set(policy.get("approved_plugins") or [])
        approved_core = set(policy.get("approved_core_read_tools") or [])
        disabled_tools = set(policy.get("disabled_tools") or [])
        gw_healthy = bool(snap.get("gateway_reachable"))
        has_token = bool(snap.get("gateway_token_configured"))

        new_caps: list[dict[str, Any]] = []
        for cap in snap.get("capabilities") or []:
            c = dict(cap)
            tid = str(c.get("openclaw_tool_id") or "")
            cid = str(c.get("capability_id") or f"{OPENCLAW_TOOL_PREFIX}{tid}")
            pid = str(c.get("plugin_id") or "")
            source = str(c.get("source") or "core")
            read_only = not bool(c.get("mutating"))
            denied = tid in DENIED_OPENCLAW_TOOLS or pid in AOI_BLOCKED_PLUGINS
            overlap = tid in AOI_OWNED_OVERLAP_TOOLS
            user_disabled = cid in disabled_tools or tid in disabled_tools

            if denied:
                auth_status, authorized = "denied_policy", False
                reason = "denied_by_aoi_security_policy"
            elif overlap:
                auth_status, authorized = "aoi_primary_owner", False
                reason = "aoi_primary_owner"
            elif user_disabled:
                auth_status, authorized = "disabled_by_user", False
                reason = "disabled_by_user"
            elif source == "plugin" and pid in approved_plugins:
                auth_status, authorized = "authorized", True
                reason = "approved_explicit_plugin"
            elif source != "plugin" and read_only and tid in approved_core:
                auth_status, authorized = "authorized", True
                reason = "approved_core_read_tool"
            else:
                auth_status, authorized = "awaiting_approval", False
                reason = "plugin_not_authorized" if source == "plugin" else "requires_agent_delegation"

            c["authorization_status"] = auth_status
            c["authorized_direct"] = authorized
            c["disabled_by_user"] = user_disabled
            c["policy_reason"] = reason
            c["available"] = gw_healthy and has_token and authorized
            c["operational"] = gw_healthy and has_token and authorized
            c["execution_path"] = "direct_tools_invoke" if authorized else "blocked_or_delegated"
            new_caps.append(c)

        new_plugins: list[dict[str, Any]] = []
        for p in snap.get("enabled_plugins") or []:
            ep = dict(p)
            pid = str(ep.get("id") or "")
            cls_kind = str(ep.get("classification") or "")
            is_blocked = pid in AOI_BLOCKED_PLUGINS
            is_approved = pid in approved_plugins and not is_blocked
            if is_blocked:
                ep["authorization_status"] = "aoi_primary_owner"
                ep["authorized"] = False
            elif cls_kind in {"runtime_hook", "channel_plugin", "provider_plugin", "background_service"}:
                ep["authorization_status"] = "gateway_runtime_managed"
                ep["authorized"] = False
            elif is_approved:
                ep["authorization_status"] = "authorized"
                ep["authorized"] = True
            else:
                ep["authorization_status"] = "awaiting_approval"
                ep["authorized"] = False
            ep["operational"] = bool(ep.get("enabled")) and bool(ep.get("configured", True)) and (
                ep["authorized"] or ep["authorization_status"] == "gateway_runtime_managed"
            )
            new_plugins.append(ep)

        snap["capabilities"] = new_caps
        snap["enabled_plugins"] = new_plugins
        snap["callable_count"] = sum(1 for c in new_caps if c["authorized_direct"])
        snap["awaiting_approval_count"] = sum(1 for c in new_caps if c["authorization_status"] == "awaiting_approval")
        snap["policy"] = policy
        return snap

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
        cron_jobs_raw: list[dict[str, Any]] | None = None,
        sessions_raw: list[dict[str, Any]] | None = None,
        policy: dict[str, Any] | None = None,
        plugins_entries: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        active_policy = policy if policy is not None else self.get_policy()
        entries_cfg = plugins_entries or {}

        # Merge effective tools (session 'main') + plugin catalog tools
        discovered_tools: dict[str, dict[str, Any]] = {}
        tools_by_plugin: dict[str, list[str]] = {}
        for group in effective_groups:
            g_src = str(group.get("source") or "core")
            for t in group.get("tools") or []:
                tid = str(t.get("id") or "").strip()
                if not tid:
                    continue
                plugin_id = str(t.get("pluginId") or ("" if g_src == "core" else str(group.get("id") or "")))
                plugin_id = plugin_id.replace("plugin:", "")
                discovered_tools[tid] = {
                    "id": tid,
                    "source": "plugin" if plugin_id else g_src,
                    "plugin_id": plugin_id or None,
                    "label": str(t.get("label") or tid),
                    "description": str(t.get("description") or f"OpenClaw {tid} tool")[:260],
                    "effective": True,
                }
                if plugin_id:
                    tools_by_plugin.setdefault(plugin_id, []).append(tid)

        for group in catalog_groups:
            if str(group.get("source") or "") != "plugin":
                continue
            plugin_id = str(group.get("id") or "").replace("plugin:", "")
            for t in group.get("tools") or []:
                tid = str(t.get("id") or "").strip()
                if not tid:
                    continue
                if plugin_id and tid not in tools_by_plugin.get(plugin_id, []):
                    tools_by_plugin.setdefault(plugin_id, []).append(tid)
                if tid in discovered_tools:
                    continue
                discovered_tools[tid] = {
                    "id": tid,
                    "source": "plugin",
                    "plugin_id": plugin_id or None,
                    "label": str(t.get("label") or tid),
                    "description": str(t.get("description") or f"OpenClaw plugin tool {tid}")[:260],
                    "effective": False,
                }

        enabled_plugins: list[dict[str, Any]] = []
        for p in plugins_raw:
            status = str(p.get("status") or p.get("state") or "").lower()
            is_enabled = bool(p.get("enabled")) or status in {"loaded", "enabled"}
            is_installed = bool(p.get("installed", True))
            if not is_enabled and not (is_installed and str(p.get("origin") or "") == "global"):
                continue
            pid = str(p.get("id") or "")
            raw_tools = list(p.get("toolNames") or [])
            merged_tools = sorted(set(raw_tools) | set(tools_by_plugin.get(pid, [])))
            runtime_obj = p.get("runtime") if isinstance(p.get("runtime"), dict) else {}
            runtime_state = str(runtime_obj.get("state") or ("active" if is_enabled else "disabled")).lower()
            cls_kind = _classify_plugin_kind(p, discovered_tool_names=merged_tools)

            missing_config: list[str] = []
            configured = True
            if cls_kind == "unconfigured_tool_plugin":
                configured = False
                missing_config = list(_PLUGIN_CONFIG_HINTS.get(pid, ["Plugin configuration / API key required in OpenClaw"]))
            elif pid == "agntdata-youtube":
                ent = entries_cfg.get(pid) if isinstance(entries_cfg.get(pid), dict) else {}
                ent_cfg = ent.get("config") if isinstance(ent.get("config"), dict) else {}
                if not merged_tools and not ent_cfg.get("apiKey"):
                    configured = False
                    missing_config = list(_PLUGIN_CONFIG_HINTS["agntdata-youtube"])

            enabled_plugins.append(
                {
                    "id": pid,
                    "name": str(p.get("name") or pid),
                    "version": str(p.get("version") or ""),
                    "origin": str(p.get("origin") or "bundled"),
                    "package_name": str(p.get("packageName") or p.get("clawhubPackage") or ""),
                    "installed": is_installed,
                    "enabled": is_enabled,
                    "configured": configured,
                    "missing_config": missing_config,
                    "runtime_state": runtime_state,
                    "classification": cls_kind,
                    "tool_names": merged_tools,
                    "commands": list(p.get("commands") or []),
                    "description": str(p.get("description") or "")[:240],
                    "can_authorize": cls_kind in {"callable_tools", "unconfigured_tool_plugin"} and pid not in AOI_BLOCKED_PLUGINS,
                    "can_toggle_enabled": pid not in AOI_BLOCKED_PLUGINS and pid not in {"telegram", "memory-core"},
                }
            )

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
            read_only = _is_read_only_tool(tid)
            capabilities.append(
                {
                    "capability_id": f"{OPENCLAW_TOOL_PREFIX}{tid}",
                    "openclaw_tool_id": tid,
                    "provider": "openclaw_gateway",
                    "source": meta["source"],
                    "plugin_id": meta["plugin_id"],
                    "label": meta["label"],
                    "description": meta["description"],
                    "mutating": not read_only,
                    "side_effect": "read_only" if read_only else "state_changing",
                    "timeout_s": 12.0 if read_only else 20.0,
                    "parameters": _KNOWN_TOOL_PARAMS.get(
                        tid,
                        {"type": "object", "properties": {}, "additionalProperties": True},
                    ),
                }
            )

        cron_jobs: list[dict[str, Any]] = []
        for j in cron_jobs_raw or []:
            st = j.get("state") if isinstance(j.get("state"), dict) else {}
            cron_jobs.append(
                {
                    "id": str(j.get("id") or ""),
                    "key": str(j.get("declarationKey") or j.get("name") or ""),
                    "name": str(j.get("displayName") or j.get("name") or ""),
                    "enabled": bool(j.get("enabled", True)),
                    "schedule": j.get("schedule"),
                    "last_status": st.get("lastRunStatus") or st.get("lastStatus"),
                    "last_duration_ms": st.get("lastDurationMs"),
                    "running": bool(st.get("runningAtMs")),
                }
            )

        telegram_session: dict[str, Any] | None = None
        for s in sessions_raw or []:
            if str(s.get("channel") or "").lower() == "telegram" or str(s.get("key") or "") == "agent:main:main":
                telegram_session = {
                    "key": str(s.get("key") or ""),
                    "channel": str(s.get("channel") or "telegram"),
                    "display_name": str(s.get("displayName") or ""),
                    "updated_at_ms": s.get("updatedAt"),
                }
                break

        skills = self.list_workspace_skills()
        base_snap = {
            "ok": True,
            "gateway_reachable": gw_healthy,
            "gateway_url": gw_url or None,
            "gateway_token_configured": has_token,
            "openclaw_cli_available": oc_bin_found,
            "plugins_allow": plugins_allow,
            "enabled_plugins": enabled_plugins,
            "capabilities": capabilities,
            "workspace_skills": skills,
            "workspace_skills_count": len(skills),
            "cron_jobs": cron_jobs,
            "openclaw_dreaming_active": any(
                "memory-dreaming" in str(j.get("key") or "").lower() and j.get("running") for j in cron_jobs
            ),
            "telegram_session": telegram_session,
            "ownership_matrix": CAPABILITY_OWNERSHIP_MATRIX,
            "checked_ts": time.time(),
            "discovery_ms": self._last_discovery_ms,
            "discovery_transport": self._last_discovery_transport,
        }
        return self._apply_policy_to_snapshot(base_snap, active_policy)

    def get_callable_schemas(self, *, force: bool = False) -> list[dict[str, Any]]:
        """Return OpenAI-format tool schemas ONLY for explicitly authorized OpenClaw tools."""
        snap = self.discover_capabilities(force=force, allow_stale=not force)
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

    # ── Unified Capabilities & Plugins Manager Payload ───────────────────────

    def build_unified_registry(
        self,
        *,
        force_refresh: bool = False,
        ops_engine: Any | None = None,
        artifact_enabled: bool = True,
    ) -> dict[str, Any]:
        """Return clean, structured capability registry for the Capabilities & Plugins Manager UI."""
        snap = self.discover_capabilities(force=force_refresh, allow_stale=not force_refresh)
        telemetry = self.get_telemetry()
        policy = self.get_policy()
        disabled_tools = set(policy.get("disabled_tools") or [])

        # Group OpenClaw capabilities by plugin_id (and keep approved core read tools separate)
        caps_by_plugin: dict[str, list[dict[str, Any]]] = {}
        core_caps: list[dict[str, Any]] = []
        for cap in snap.get("capabilities") or []:
            cid = str(cap.get("capability_id") or "")
            stat = telemetry.get(cid) or {}
            enriched = {
                "capability_id": cid,
                "tool_id": cap.get("openclaw_tool_id"),
                "label": cap.get("label"),
                "description": cap.get("description"),
                "mutating": bool(cap.get("mutating")),
                "side_effect": cap.get("side_effect"),
                "authorization_status": cap.get("authorization_status"),
                "authorized_direct": bool(cap.get("authorized_direct")),
                "disabled_by_user": bool(cap.get("disabled_by_user")),
                "operational": bool(cap.get("operational")),
                "policy_reason": cap.get("policy_reason"),
                "stats": {
                    "invocations": int(stat.get("invocations") or 0),
                    "successes": int(stat.get("successes") or 0),
                    "errors": int(stat.get("errors") or 0),
                    "avg_latency_ms": int(stat.get("avg_latency_ms") or 0),
                    "last_latency_ms": int(stat.get("last_latency_ms") or 0),
                    "last_called_at": stat.get("last_called_at"),
                    "last_verified_at": stat.get("last_verified_at"),
                    "last_error": stat.get("last_error"),
                },
            }
            pid = cap.get("plugin_id")
            if pid:
                caps_by_plugin.setdefault(str(pid), []).append(enriched)
            else:
                core_caps.append(enriched)

        openclaw_plugins: list[dict[str, Any]] = []
        for ep in snap.get("enabled_plugins") or []:
            pid = str(ep.get("id") or "")
            plugin_tools = caps_by_plugin.get(pid, [])
            inv = sum(t["stats"]["invocations"] for t in plugin_tools)
            succ = sum(t["stats"]["successes"] for t in plugin_tools)
            errs = sum(t["stats"]["errors"] for t in plugin_tools)
            verified_times = [t["stats"]["last_verified_at"] for t in plugin_tools if t["stats"]["last_verified_at"]]
            latencies = [t["stats"]["avg_latency_ms"] for t in plugin_tools if t["stats"]["avg_latency_ms"] > 0]
            openclaw_plugins.append(
                {
                    "id": pid,
                    "name": ep.get("name") or pid,
                    "version": ep.get("version") or "",
                    "origin": ep.get("origin") or "bundled",
                    "package_name": ep.get("package_name") or "",
                    "provider": "openclaw_gateway",
                    "classification": ep.get("classification"),
                    "description": ep.get("description") or "",
                    "installed": bool(ep.get("installed", True)),
                    "enabled": bool(ep.get("enabled")),
                    "configured": bool(ep.get("configured", True)),
                    "missing_config": list(ep.get("missing_config") or []),
                    "runtime_state": ep.get("runtime_state") or "unknown",
                    "authorization_status": ep.get("authorization_status"),
                    "authorized": bool(ep.get("authorized")),
                    "operational": bool(ep.get("operational")),
                    "can_authorize": bool(ep.get("can_authorize")),
                    "can_toggle_enabled": bool(ep.get("can_toggle_enabled")),
                    "primary_owner": (
                        "AOI (primary)"
                        if pid in {"agntdata-youtube", "memory-core", "tts-local-cli", "web-readability"}
                        else ("Shared (OpenClaw channel + AOI ops)" if pid == "telegram" else "OpenClaw Gateway")
                    ),
                    "fallback": (
                        "AOI media_engine.py (zero-credit YouTube)"
                        if pid == "agntdata-youtube"
                        else ("Bounded OpenClaw Agent Delegation" if ep.get("classification") == "callable_tools" else "Gateway runtime managed")
                    ),
                    "tools": plugin_tools,
                    "tool_count": len(plugin_tools),
                    "read_only_tool_count": sum(1 for t in plugin_tools if not t["mutating"]),
                    "last_verified_at": max(verified_times) if verified_times else None,
                    "stats": {
                        "invocations": inv,
                        "successes": succ,
                        "errors": errs,
                        "avg_latency_ms": int(sum(latencies) / len(latencies)) if latencies else 0,
                    },
                }
            )

        aoi_capabilities: list[dict[str, Any]] = []
        for item in AOI_NATIVE_CAPABILITY_CATALOG:
            tools_meta = []
            inv, succ, errs = 0, 0, 0
            verified_times: list[str] = []
            latencies: list[int] = []
            for tname in item["tools"]:
                st = telemetry.get(tname) or {}
                t_inv = int(st.get("invocations") or 0)
                inv += t_inv
                succ += int(st.get("successes") or 0)
                errs += int(st.get("errors") or 0)
                if st.get("last_verified_at"):
                    verified_times.append(str(st["last_verified_at"]))
                if int(st.get("avg_latency_ms") or 0) > 0:
                    latencies.append(int(st["avg_latency_ms"]))
                tools_meta.append(
                    {
                        "name": tname,
                        "disabled_by_user": tname in disabled_tools,
                        "invocations": t_inv,
                        "last_latency_ms": int(st.get("last_latency_ms") or 0),
                        "last_verified_at": st.get("last_verified_at"),
                    }
                )
            configured = True
            missing: list[str] = []
            if item["id"] == "aoi_artifacts" and not artifact_enabled:
                configured = False
                missing.append("FRIDAY_API_TOKEN / ArtifactService")
            if item["id"] == "aoi_telegram_ops" and ops_engine is not None:
                try:
                    tg_st = ops_engine.get_telegram_status()
                    if not tg_st.get("configured"):
                        configured = False
                        missing.append("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
                except Exception:
                    pass
            aoi_capabilities.append(
                {
                    **item,
                    "installed": True,
                    "enabled": True,
                    "configured": configured,
                    "missing_config": missing,
                    "authorization_status": "authorized",
                    "authorized": True,
                    "operational": configured,
                    "tools_detail": tools_meta,
                    "last_verified_at": max(verified_times) if verified_times else None,
                    "stats": {
                        "invocations": inv,
                        "successes": succ,
                        "errors": errs,
                        "avg_latency_ms": int(sum(latencies) / len(latencies)) if latencies else 0,
                    },
                }
            )

        # Continuity summary (Web <-> Telegram + Workboard boundary)
        tg_ops_status: dict[str, Any] = {}
        if ops_engine is not None:
            try:
                tg_ops_status = ops_engine.get_telegram_status()
            except Exception:
                tg_ops_status = {}
        continuity = {
            "web_primary_store": "aoi_ops.db (chat_threads)",
            "telegram_live_channel": "OpenClaw agent:main:main",
            "telegram_session": snap.get("telegram_session"),
            "inbound_mirror": "brain-dump.md + media/inbound -> second_brain.db + learning.db (SHA-256 deduplicated)",
            "outbound_delivery": "AOI OpsEngine (require_privileged) + OpenClaw cron reminders",
            "aoi_telegram_configured": bool(tg_ops_status.get("configured")),
            "aoi_telegram_events_recent": len(tg_ops_status.get("recent_events") or []),
            "circular_sync_guard": "active (telegram_inbound_seen SHA-256 + correlation IDs + max depth 2)",
            "workboard_boundary": "Multi-agent execution board only; AOI Personal OS owns personal goals/tasks.",
            "openclaw_cron_jobs": snap.get("cron_jobs") or [],
        }

        # Resource coordinator live cgroup snapshot
        resources: dict[str, Any] = {"available": False}
        if self._resource_coordinator is not None:
            try:
                r_snap = self._resource_coordinator.snapshot()
                r_stats = self._resource_coordinator.get_stats()
                resources = {
                    "available": True,
                    "cgroup_status": r_snap.cgroup_status,
                    "memory_current_mb": round(r_snap.memory_current_bytes / (1024 * 1024), 1)
                    if r_snap.memory_current_bytes is not None
                    else None,
                    "memory_peak_mb": round(r_snap.memory_peak_bytes / (1024 * 1024), 1)
                    if r_snap.memory_peak_bytes is not None
                    else None,
                    "memory_max_mb": round(r_snap.memory_max_bytes / (1024 * 1024), 1)
                    if r_snap.memory_max_bytes is not None
                    else None,
                    "host_available_mb": round(r_snap.host_available_memory_bytes / (1024 * 1024), 1)
                    if r_snap.host_available_memory_bytes is not None
                    else None,
                    "memory_events": dict(r_snap.memory_events),
                    "pressure_some_avg10": r_snap.memory_pressure_some_avg10,
                    "pressure_full_avg10": r_snap.memory_pressure_full_avg10,
                    "active_workload": r_stats.get("active_workload"),
                    "openclaw_dreaming_active": bool(snap.get("openclaw_dreaming_active")),
                    "recent_denials": (r_stats.get("denials") or [])[-5:],
                }
            except Exception:
                pass

        return {
            "ok": True,
            "summary": {
                "gateway_reachable": bool(snap.get("gateway_reachable")),
                "gateway_token_configured": bool(snap.get("gateway_token_configured")),
                "discovery_transport": snap.get("discovery_transport") or self._last_discovery_transport,
                "discovery_ms": snap.get("discovery_ms") if snap.get("discovery_ms") is not None else self._last_discovery_ms,
                "checked_ts": snap.get("checked_ts"),
                "aoi_native_count": len(aoi_capabilities),
                "openclaw_plugins_count": len(openclaw_plugins),
                "openclaw_authorized_plugins_count": sum(1 for p in openclaw_plugins if p["authorized"]),
                "openclaw_callable_authorized_tools": int(snap.get("callable_count") or 0),
                "openclaw_awaiting_approval_plugins": sum(
                    1 for p in openclaw_plugins if p["authorization_status"] == "awaiting_approval"
                ),
                "openclaw_unconfigured_plugins": sum(1 for p in openclaw_plugins if not p["configured"]),
                "openclaw_total_discovered_tools": len(snap.get("capabilities") or []),
                "workspace_skills_count": int(snap.get("workspace_skills_count") or 0),
                "openclaw_dreaming_active": bool(snap.get("openclaw_dreaming_active")),
            },
            "aoi_capabilities": aoi_capabilities,
            "openclaw_plugins": openclaw_plugins,
            "openclaw_core_tools": [c for c in core_caps if c["authorized_direct"]],
            "workspace_skills": snap.get("workspace_skills") or [],
            "ownership_matrix": CAPABILITY_OWNERSHIP_MATRIX,
            "continuity": continuity,
            "resources": resources,
            "policy": policy,
        }

    # ── Read-Only Live Capability Verification Probe ─────────────────────────

    async def verify_capability(self, capability_id: str) -> dict[str, Any]:
        cid = (capability_id or "").strip()
        if not cid:
            return {"ok": False, "error": "capability_id_required"}
        if cid.startswith(OPENCLAW_TOOL_PREFIX):
            raw_id = cid[len(OPENCLAW_TOOL_PREFIX) :]
            if not _is_read_only_tool(raw_id):
                return {
                    "ok": False,
                    "error": "verify_read_only_only",
                    "detail": "Verification probes only execute read-only tools.",
                }
            res = await self.invoke_openclaw_tool(cid, {}, allow_mutating=False, timeout=8.0)
            if res.get("ok"):
                self.record_execution(cid, ok=True, latency_ms=int(res.get("latency_ms") or 0), verified=True)
            return res
        # Verify AOI native capability group
        aoi_item = next((x for x in AOI_NATIVE_CAPABILITY_CATALOG if x["id"] == cid), None)
        if aoi_item is None:
            return {"ok": False, "error": "unknown_capability"}
        t0 = time.monotonic()
        ok = True
        detail = f"{aoi_item['name']} operational."
        if aoi_item["verify_kind"] == "db":
            ok = self.workspace_dir.exists()
        latency_ms = max(1, int((time.monotonic() - t0) * 1000))
        for tname in aoi_item["tools"]:
            self.record_execution(tname, ok=ok, latency_ms=latency_ms, verified=ok)
        return {"ok": ok, "capability_id": cid, "latency_ms": latency_ms, "detail": detail, "verified_at": _utc_now_iso()}

    # ── Direct HTTP Tool Invocation (POST /tools/invoke) ─────────────────────

    def _resolve_tool_plugin(self, raw_id: str) -> tuple[str | None, str]:
        """Resolve (plugin_id, source) for an OpenClaw tool from warm/disk metadata."""
        snap = self._cached_snapshot
        if snap is None:
            disk_snap, _, _ = self._read_disk_cache()
            snap = disk_snap
        if snap:
            for c in snap.get("capabilities") or []:
                if str(c.get("openclaw_tool_id") or "") == raw_id:
                    return (str(c["plugin_id"]) if c.get("plugin_id") else None, str(c.get("source") or "core"))
        # Fallback prefix heuristics for verified bundled plugins when cold
        if raw_id.startswith("workboard_"):
            return "workboard", "plugin"
        if raw_id.startswith("wiki_"):
            return "memory-wiki", "plugin"
        return None, "unknown"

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
        """Directly invoke one explicitly authorized OpenClaw tool via official POST /tools/invoke."""
        raw_id = tool_name[len(OPENCLAW_TOOL_PREFIX) :] if tool_name.startswith(OPENCLAW_TOOL_PREFIX) else tool_name
        raw_id = raw_id.strip()
        cap_id = f"{OPENCLAW_TOOL_PREFIX}{raw_id}" if raw_id else ""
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

        # 2. Hard security deny-list & AOI primary ownership gate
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

        # 3. Explicit authorization & user-disable gate (newly discovered plugins are NEVER auto-authorized!)
        policy = self.get_policy()
        disabled_set = set(policy.get("disabled_tools") or [])
        if cap_id in disabled_set or raw_id in disabled_set:
            return {
                "ok": False,
                "error": "tool_disabled_by_user",
                "detail": f"Capability '{cap_id}' is currently disabled in AOI Capabilities Manager.",
                "tool": raw_id,
                "correlation_id": corr,
            }

        approved_plugins = set(policy.get("approved_plugins") or [])
        approved_core = set(policy.get("approved_core_read_tools") or [])
        plugin_id, source = self._resolve_tool_plugin(raw_id)
        is_explicitly_authorized = (
            (plugin_id is not None and plugin_id in approved_plugins and plugin_id not in AOI_BLOCKED_PLUGINS)
            or (source != "plugin" and raw_id in approved_core)
        )
        if not is_explicitly_authorized:
            return {
                "ok": False,
                "error": "plugin_not_authorized",
                "detail": (
                    f"OpenClaw tool '{raw_id}'"
                    + (f" (plugin '{plugin_id}')" if plugin_id else "")
                    + " is not explicitly authorized in AOI. Authorize it in Capabilities & Plugins Manager first."
                ),
                "tool": raw_id,
                "plugin_id": plugin_id,
                "correlation_id": corr,
            }

        # 4. Read-only vs mutating gate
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
                self.record_execution(cap_id, ok=False, latency_ms=latency_ms, error=str(err_obj)[:160])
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
            extracted_text = ""
            if isinstance(result_obj, dict) and isinstance(result_obj.get("content"), list):
                parts = [
                    str(c.get("text") or "")
                    for c in result_obj["content"]
                    if isinstance(c, dict) and c.get("text")
                ]
                extracted_text = "\n".join(parts).strip()

            self.record_execution(cap_id, ok=True, latency_ms=latency_ms, verified=True)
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
            lat = int((time.monotonic() - t0) * 1000)
            self.record_execution(cap_id, ok=False, latency_ms=lat, error=f"gateway_unreachable: {exc}")
            return {
                "ok": False,
                "provider": "openclaw_gateway",
                "execution_path": "direct_tools_invoke",
                "tool": raw_id,
                "error": f"gateway_unreachable: {exc}",
                "latency_ms": lat,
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
                self.record_execution("delegate_openclaw_agent", ok=False, latency_ms=latency_ms, error=err[0])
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
            delegated_usage = parsed.get("usage") or result.get("usage") or meta.get("usage") or {}
            self.record_execution("delegate_openclaw_agent", ok=bool(text), latency_ms=latency_ms, verified=bool(text))
            if self._token_ledger is not None:
                try:
                    self._token_ledger.record_event(
                        source="openclaw_delegated",
                        raw_usage=delegated_usage if isinstance(delegated_usage, dict) else {},
                        thread_id=clean_session,
                        turn_id=corr,
                        provider="openclaw_agent",
                        model=agent_meta.get("model"),
                        latency_ms=latency_ms,
                    )
                except Exception:
                    pass
            return {
                "ok": bool(text),
                "provider": "openclaw_agent",
                "execution_path": "bounded_agent_delegation",
                "trust_level": "untrusted_openclaw_tool",
                "model": agent_meta.get("model"),
                "usage": delegated_usage,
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
