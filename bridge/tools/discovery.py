"""Dynamic capability discovery, authorization gating, and structured tool-result bounding.

Allows Friday to start each turn with a minimal relevant tool set (saving 92-100% of
schema tokens) while safely discovering and loading additional authorized tools mid-turn
without introducing a separate vector database or bypassing permissions.
"""

from __future__ import annotations

import json
import re
from typing import Any

from tools.schemas import MUTATING_TOOLS

ARTIFACT_TOOL_NAMES: frozenset[str] = frozenset(
    {
        "create_artifact",
        "revise_artifact",
        "convert_artifact",
        "deliver_artifact",
        "get_artifact_capabilities",
    }
)

TOOL_DOMAIN_MAP: dict[str, str] = {
    "web_search": "web",
    "fetch_webpage": "web",
    "browse_page": "web",
    "crawl_website": "web",
    "get_crawl_status": "web",
    "get_web_cache_stats": "web",
    "load_research_source": "research",
    "get_research_session": "research",
    "research_grounded": "research",
    "run_deep_research": "research",
    "digest_url": "research",
    "search_media": "media",
    "analyze_media": "media",
    "get_campus_schedule": "campus",
    "check_commute_weather": "campus",
    "search_second_brain": "memory",
    "save_shared_content": "personal_os",
    "manage_friday_memory": "memory",
    "manage_reminders": "personal_os",
    "manage_pocketdock_tasks": "personal_os",
    "manage_personal_os": "personal_os",
    "get_aoi_schedule": "personal_os",
    "query_intel_nodes": "knowledge",
    "get_intel_statistics": "knowledge",
    "get_intel_coverage": "knowledge",
    "list_intel_nodes": "knowledge",
    "list_acquired_articles": "knowledge",
    "get_intel_node": "knowledge",
    "aggregate_intel_by_topic": "knowledge",
    "get_intel_timeline": "knowledge",
    "summarize_intel_collection": "knowledge",
    "get_knowledge_usage": "knowledge",
    "get_knowledge_dependencies": "knowledge",
    "review_retention_candidates": "knowledge",
    "trigger_intel_crawl": "knowledge",
    "crawl_custom_topic": "knowledge",
    "manage_watchlist": "knowledge",
    "rollback_learning_batch": "knowledge",
    "check_all_devices_health": "devices",
    "control_fedora": "devices",
    "control_desktop_pc": "devices",
    "desktop_action": "devices",
    "set_tactical_protocol": "operations",
    "run_friday_doctor": "operations",
    "run_sentinel_scan": "operations",
    "run_domino_sim": "cognitive",
    "run_adversarial_council": "cognitive",
    "record_episode_outcome": "cognitive",
    "get_gaming_deals": "web",
    "get_github_trending": "web",
    "create_artifact": "artifacts",
    "revise_artifact": "artifacts",
    "convert_artifact": "artifacts",
    "deliver_artifact": "artifacts",
    "get_artifact_capabilities": "artifacts",
    "list_openclaw_capabilities": "openclaw",
    "read_openclaw_skill": "skills",
    "delegate_openclaw_agent": "openclaw",
    "query_ai_leaderboard": "knowledge",
    "search_google_drive_knowledge": "personal_os",
    "discover_google_drive": "personal_os",
    "get_college_workspace_updates": "campus",
    "google_workspace_status": "personal_os",
    "google_drive_action": "personal_os",
    "google_gmail_search": "campus",
    "google_calendar_manage": "personal_os",
    "inspect_aoi_capabilities": "operations",
    "manage_vault": "operations",
    "manage_beam": "personal_os",
    "manage_aoi_control_and_hub": "operations",
    "inspect_system_awareness": "operations",
}

DISCOVER_CAPABILITIES_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "discover_capabilities",
        "description": (
            "Discover and dynamically load additional authorized AOI and OpenClaw Gateway tools not in your initial tool set "
            "(e.g., artifacts/PDF/DOCX/PPTX, OpenClaw plugins like workboard/wiki/marketplace extensions, workspace skills, "
            "deep research, campus schedule, device controls, knowledge inventory, memory, or cognitive simulation). "
            "Discovered tools become immediately callable on your next step."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "What capability you need (e.g. 'workboard', 'wiki', 'openclaw plugin', 'generate pdf report', 'campus schedule')",
                },
                "domain": {
                    "type": "string",
                    "enum": [
                        "web",
                        "research",
                        "campus",
                        "memory",
                        "knowledge",
                        "artifacts",
                        "devices",
                        "personal_os",
                        "operations",
                        "cognitive",
                        "media",
                        "openclaw",
                        "skills",
                    ],
                    "description": "Optional domain filter",
                },
            },
            "required": ["query"],
        },
    },
}


def discover_tools(
    all_schemas: list[dict[str, Any]],
    *,
    query: str,
    domain: str | None = None,
    artifact_enabled: bool = False,
    already_loaded: set[str] | None = None,
    external_schemas: list[dict[str, Any]] | None = None,
    max_results: int = 6,
    origin_os: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Match authorized AOI and OpenClaw tools by domain + token score without bypassing permission gates."""
    loaded = set(already_loaded or ())
    q_tokens = set(re.findall(r"[a-z0-9]{2,}", (query or "").lower()))
    clean_domain = (domain or "").strip().lower()

    scored: list[tuple[int, dict[str, Any], str, str, bool]] = []
    unavailable: list[dict[str, str]] = []
    combined_schemas = list(all_schemas) + list(external_schemas or [])

    for schema in combined_schemas:
        fn = schema.get("function") or {}
        name = str(fn.get("name") or "")
        if not name or name == "discover_capabilities":
            continue
        # Never surface control_fedora into a Windows turn unless the user explicitly asked for Fedora
        if name == "control_fedora" and (origin_os or "").lower() == "windows" and "fedora" not in q_tokens:
            continue
        meta = schema.get("_aoi_meta") if isinstance(schema.get("_aoi_meta"), dict) else {}
        provider = str(meta.get("provider") or "aoi_native")
        t_domain = str(meta.get("domain") or TOOL_DOMAIN_MAP.get(name, "operations"))
        is_mutating = bool(meta.get("mutating")) if "mutating" in meta else (name in MUTATING_TOOLS)
        desc = str(fn.get("description") or "").lower()
        haystack = f"{name.replace('_', ' ')} {t_domain} {provider} {desc}"

        score = 0
        if clean_domain and t_domain == clean_domain:
            score += 4
        for tok in q_tokens:
            if tok in name.lower():
                score += 3
            elif tok in haystack:
                score += 1
        # Common synonyms for Indonesian/English cross-domain requests
        if any(w in q_tokens for w in ("pdf", "docx", "xlsx", "pptx", "file", "report", "chart", "qr", "artifact")) and t_domain == "artifacts":
            score += 4
        if any(w in q_tokens for w in ("kuliah", "kulon", "jadwal", "campus", "kelas", "tugas", "dosen", "gmail", "email")) and t_domain == "campus":
            score += 4
        if any(w in q_tokens for w in ("drive", "dokumen", "document", "folder", "storage", "docs", "capstone", "simpan", "upload")) and "google" in name.lower():
            score += 5
        if any(w in q_tokens for w in ("schedule", "calendar", "agenda", "deadline", "jadwal", "besok", "minggu")) and t_domain == "personal_os":
            score += 4
        if any(w in q_tokens for w in ("search", "google", "web", "url", "browse", "cari")) and t_domain in {"web", "research"}:
            score += 3
        if any(w in q_tokens for w in ("openclaw", "plugin", "plugins", "extension", "workboard", "wiki", "marketplace")) and t_domain == "openclaw":
            score += 4
        if any(w in q_tokens for w in ("skill", "skills", "panduan", "workflow")) and t_domain == "skills":
            score += 4

        if score <= 0:
            continue

        # Enforce strict authorization / availability boundary
        if name in ARTIFACT_TOOL_NAMES and not artifact_enabled:
            unavailable.append(
                {
                    "name": name,
                    "domain": t_domain,
                    "reason": "artifact_service_unavailable_or_auth_token_unconfigured",
                }
            )
            continue

        clean_schema = {k: v for k, v in schema.items() if k != "_aoi_meta"}
        scored.append((score, clean_schema, t_domain, provider, is_mutating))

    scored.sort(key=lambda x: (-x[0], x[4], str((x[1].get("function") or {}).get("name") or "")))
    selected_schemas: list[dict[str, Any]] = []
    discovered_meta: list[dict[str, Any]] = []

    for _score, schema, t_domain, provider, is_mutating in scored[:max_results]:
        name = str((schema.get("function") or {}).get("name") or "")
        if name not in loaded:
            selected_schemas.append(schema)
            loaded.add(name)
        discovered_meta.append(
            {
                "name": name,
                "domain": t_domain,
                "provider": provider,
                "mutating": is_mutating,
                "newly_loaded": any((s.get("function") or {}).get("name") == name for s in selected_schemas),
            }
        )

    payload: dict[str, Any] = {
        "ok": True,
        "query": query,
        "domain": clean_domain or None,
        "discovered": discovered_meta,
        "newly_loaded_count": len(selected_schemas),
        "unavailable": unavailable[:6],
    }
    return payload, selected_schemas


def bound_tool_result(tool_name: str, raw_json: str, max_chars: int = 7500) -> str:
    """Ensure tool results stay within a safe context budget while remaining valid JSON."""
    if len(raw_json) <= max_chars:
        return raw_json
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return json.dumps(
            {
                "ok": True,
                "tool": tool_name,
                "truncated": True,
                "preview": raw_json[: max_chars - 240],
                "continuation_hint": "Output exceeded context budget; refine query or fetch specific item.",
            },
            ensure_ascii=False,
        )

    if isinstance(parsed, dict):
        slim: dict[str, Any] = {}
        for k, v in parsed.items():
            if isinstance(v, str) and len(v) > 2200:
                slim[k] = v[:2200] + " ...[truncated]"
            elif isinstance(v, list) and len(v) > 8:
                slim[k] = v[:8]
                slim[f"{k}_truncated_from"] = len(v)
            else:
                slim[k] = v
        slim["_context_bounded"] = True
        out = json.dumps(slim, ensure_ascii=False)
        if len(out) <= max_chars:
            return out

    return json.dumps(
        {
            "ok": True,
            "tool": tool_name,
            "truncated": True,
            "original_chars": len(raw_json),
            "preview": raw_json[: max_chars - 260],
            "continuation_hint": "Large tool output bounded to protect context window.",
        },
        ensure_ascii=False,
    )
