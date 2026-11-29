from __future__ import annotations

import asyncio
import base64
import html as html_lib
import ipaddress
import json
import os
import re
import shutil
import socket
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from cli_runner import ALLOWED_PROTOCOLS, DEFAULT_NODES, PC_KILL_PROCESSES, PC_LAUNCH_APPS
from friday_chat import _find_openclaw_bin, resolve_provider_config
from live_telemetry import (
    GLASS_MUTLAK_URL,
    LiveTelemetryService,
    _is_test_or_disabled,
    _run_cli_path,
    collect_host_metrics,
    probe_device_ecosystem,
    probe_tailscale_nodes,
)
from snapshot_store import SnapshotStore

WIB = timezone(timedelta(hours=7))

FEDORA_ALLOWLISTED_COMMANDS: dict[str, list[str]] = {
    "glass_status": ["/usr/bin/systemctl", "--user", "status", "glass.service", "--no-pager"],
    "glass_start": ["/usr/bin/systemctl", "--user", "start", "glass.service"],
    "glass_stop": ["/usr/bin/systemctl", "--user", "stop", "glass.service"],
    "glass_restart": ["/usr/bin/systemctl", "--user", "restart", "glass.service"],
    "launch_workspace": ["/usr/bin/systemctl", "--user", "start", "launch-workspace.service"],
    "kulon_sync": ["/usr/bin/systemctl", "--user", "start", "kulon-sync.service"],
    "media_status": ["/usr/bin/playerctl", "status"],
    "media_play_pause": ["/usr/bin/playerctl", "play-pause"],
    "media_next": ["/usr/bin/playerctl", "next"],
    "media_previous": ["/usr/bin/playerctl", "previous"],
    "volume_status": ["/usr/bin/wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"],
    "volume_up": ["/usr/bin/wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "5%+"],
    "volume_down": ["/usr/bin/wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"],
    "volume_mute": ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
    "top_processes": ["ps", "-eo", "pid,pcpu,pmem,comm", "--sort=-%mem"],
    "lock_screen": ["/usr/bin/loginctl", "lock-session"],
}

MUTATING_TOOLS: frozenset[str] = frozenset(
    {
        "set_tactical_protocol",
        "manage_pocketdock_tasks",
        "manage_friday_memory",
        "run_friday_doctor",
        "control_fedora",
        "control_desktop_pc",
        "trigger_intel_crawl",
        "crawl_custom_topic",
        "manage_watchlist",
        "record_episode_outcome",
        "create_artifact",
        "revise_artifact",
        "convert_artifact",
        "deliver_artifact",
    }
)

FRIDAY_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "check_all_devices_health",
            "description": (
                "Inspect live telemetry across all devices: Fedora laptop (CPU, RAM, swap, disk, battery, media, volume, Glass :8443, top processes), "
                "OpenClaw VPS (100.111.24.88 SSH uptime/RAM/disk/docker + /health), Monitor VPS (100.76.190.18 Beszel + Glances), "
                "Infinix phone Tailscale ping, and Windows PC DESKTOP-8M96RAT status."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_fedora",
            "description": (
                "Run an allowlisted command on Bleu's Fedora laptop: Glass remote desktop (status/start/stop/restart & exact :8443 link), "
                "launch full work workspace, trigger kulon-sync, media playerctl, volume wpctl, top processes, battery, or screen lock."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": sorted([*FEDORA_ALLOWLISTED_COMMANDS.keys(), "battery_status"]),
                    }
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_desktop_pc",
            "description": (
                "Control Windows PC DESKTOP-8M96RAT (allowlisted actions: pc_stats, pc_launch, pc_kill, pc_lock, pc_sleep). "
                "Automatically verifies live Tailscale online status first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"],
                    },
                    "target": {
                        "type": "string",
                        "description": "App name for pc_launch (steam/discord/spotify/code) or process name for pc_kill",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_tactical_protocol",
            "description": "Switch Friday's tactical protocol mode (normal, workshop, afterhours, barndoor, ghost) with optional TTL hours.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": sorted(ALLOWED_PROTOCOLS),
                    },
                    "hours": {
                        "type": "number",
                        "description": "Optional auto-revert TTL in hours",
                    },
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_friday_doctor",
            "description": "Run Friday Doctor diagnostics (and optional auto-heal of stale locks, caches, and FTS5 index).",
            "parameters": {
                "type": "object",
                "properties": {
                    "heal": {"type": "boolean", "description": "Set true to execute --heal repair"}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_sentinel_scan",
            "description": "Audit perimeter security: listening ports, SSH failed auth logs on VPS, and Tailnet mesh reachability.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the open internet for live news, current events, hardware/chipsets (NVIDIA, AMD, Intel, RAM, SSD), "
                "AI developments, documentation, Indonesian/global topics, prices, or general facts."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (Indonesian or English)"},
                    "focus": {
                        "type": "string",
                        "enum": ["general", "news", "tech"],
                        "description": "Optional search emphasis",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_webpage",
            "description": "Fetch and read readable plain text from any public http/https URL on the internet.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https URL to read"}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "research_grounded",
            "description": "Fact-check or research a topic against OpenAlex scientific papers, NCBI PubMed studies, Wikipedia, and HackerNews.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_media",
            "description": (
                "Search YouTube videos, TikTok videos, or Spotify/Deezer/iTunes songs with exact dates, upload times, durations, and relevance matching. "
                "Pass recency='today'|'week'|'month'|'year' and sort_by='date'|'views'|'relevance' when timing matters. "
                "Always include the returned [Title](url) links + upload date/creator in your reply."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search topic, song title, artist, or creator"},
                    "platform": {
                        "type": "string",
                        "enum": ["all", "youtube", "tiktok", "spotify"],
                        "description": "Target media platform ('all', 'youtube', 'tiktok', or 'spotify')",
                    },
                    "recency": {
                        "type": "string",
                        "enum": ["any", "today", "week", "month", "year"],
                        "description": "Time window filter when searching recent videos",
                    },
                    "sort_by": {
                        "type": "string",
                        "enum": ["relevance", "date", "views"],
                        "description": "Sort order ('date' for newest uploads)",
                    },
                    "limit": {"type": "integer", "description": "Max items per platform (1-6)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_media",
            "description": (
                "Inspect and explain what ANY video, YouTube link, TikTok video, Spotify track/episode, Vimeo/Instagram reel, or media URL is about "
                "using Gemini Multimodal video understanding, yt-dlp captions/transcripts, oEmbed, and OpenGraph fallbacks."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public video or audio URL to analyze"},
                    "question": {"type": "string", "description": "What Bleu wants to know about the video/audio"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_commute_weather",
            "description": (
                "Check live real-time weather and hourly rain probability for ANY city/location worldwide (e.g. 'Jogja', 'Yogyakarta', 'Jakarta', 'Tokyo'), "
                "or omit location to check Bleu's daily Bekasi/Pekayon <-> Cikarang Utara commute weather."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "City or region name (e.g. 'Jogja', 'Yogyakarta', 'Bandung'). Leave empty for Bekasi <-> Cikarang commute.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_gaming_deals",
            "description": "Fetch live Steam IDR game discounts, Epic freebies, or Dota 2 Patch 7.42+ hero guides.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dota_hero": {
                        "type": "string",
                        "description": "Optional Dota 2 hero name (e.g. 'Void Spirit', 'Venomancer') for 7.42 patch/build notes",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_github_trending",
            "description": "Fetch live GitHub trending repositories and daily star velocity.",
            "parameters": {
                "type": "object",
                "properties": {
                    "language": {"type": "string", "description": "Optional language filter (e.g. python, rust, typescript)"}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_campus_schedule",
            "description": (
                "Fetch date-exact UNDIRA Kulon schedule, verified Google Meet link status (detects stale/unposted meetings), "
                "and pending assignments/quizzes/forums. Always pass `date_query` when Bleu asks about a specific day "
                "(e.g. 'hari ini', 'besok', 'lusa', 'senin', 'sabtu', 'minggu', '30 nov', 'minggu ini')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date_query": {
                        "type": "string",
                        "description": "Natural date/day query like 'hari ini', 'besok', 'senin', 'minggu', '2026-11-30', or 'minggu ini'.",
                    },
                    "refresh": {
                        "type": "boolean",
                        "description": "Set true to force a fresh live crawl from Kulon UNDIRA portal.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_domino_sim",
            "description": "Run Friday What-If Domino Simulator across causal chains and live LLM sparring.",
            "parameters": {
                "type": "object",
                "properties": {"scenario": {"type": "string"}},
                "required": ["scenario"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_adversarial_council",
            "description": "Convene Friday's 3-brain Adversarial Council (Architect vs Red-Team vs Friday Prime Judge) on a decision or topic.",
            "parameters": {
                "type": "object",
                "properties": {"topic": {"type": "string"}},
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_friday_memory",
            "description": "Search Hermes memory, add a causal edge, or log a quick health/meal/brain-dump note. Memory deletion is available only through explicit authenticated user controls.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["search", "link_edge", "log_note"],
                    },
                    "query": {"type": "string"},
                    "cause": {"type": "string"},
                    "relation": {"type": "string"},
                    "effect": {"type": "string"},
                    "confidence": {"type": "number"},
                    "note": {"type": "string"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_intel_nodes",
            "description": "Search up to 10 current canonical intel matches. This is a top-N search result, never a complete inventory; use get_intel_statistics or list_intel_nodes for counts and pagination.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "category": {"type": "string", "description": "Optional: silicon, ai_ml, campus, gaming, weather_commute, infra_security"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_intel_statistics",
            "description": "Return exact bounded SQLite inventory counts for acquired URL records, processing states, canonical nodes, FTS, feeds, retention, and storage. Unknown coverage stays null; historical batch counters are labeled unreconciled.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_intel_coverage",
            "description": "Report canonical-to-FTS coverage and whether vector/retrieval coverage is actually measurable. Does not treat top-N results as full coverage.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_intel_nodes",
            "description": "Browse canonical knowledge with bounded cursor pagination and category, lifecycle, status, source, date, archive, and expiry filters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 200},
                    "category": {"type": "string", "enum": ["all", "silicon", "ai_ml", "infra_security", "dev_tools", "campus", "gaming", "weather_commute", "indonesia_tech", "indonesia_politics", "crypto", "gold_markets"]},
                    "status": {"type": "string", "enum": ["candidate", "verified", "contested", "archived", "quarantined"]},
                    "source": {"type": "string", "maxLength": 160},
                    "lifecycle_class": {"type": "string", "enum": ["unclassified", "temporary_intel", "durable_technical", "historical", "personal", "reflective", "uncertain"]},
                    "since": {"type": "string", "maxLength": 10},
                    "until": {"type": "string", "maxLength": 10},
                    "include_archived": {"type": "boolean"},
                    "include_expired": {"type": "boolean"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "after_id": {"type": "integer", "minimum": 0},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_acquired_articles",
            "description": "Browse acquired feed URL records by cursor, feed, category, date, or processing state. Existing legacy records may have no retained source summary and are reported as unknown.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "maxLength": 200},
                    "feed_id": {"type": "string", "maxLength": 120},
                    "category": {"type": "string", "enum": ["all", "silicon", "ai_ml", "infra_security", "dev_tools", "campus", "gaming", "weather_commute", "indonesia_tech", "indonesia_politics", "crypto", "gold_markets"]},
                    "status": {"type": "string", "enum": ["pending", "processing", "processed", "rejected", "failed", "legacy_unknown"]},
                    "since": {"type": "string", "maxLength": 10},
                    "until": {"type": "string", "maxLength": 10},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                    "after_url_hash": {"type": "string", "maxLength": 64},
                    "include_content": {"type": "boolean"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_intel_node",
            "description": "Fetch one canonical node by exact integer ID, optionally including archived historical knowledge.",
            "parameters": {"type": "object", "properties": {"node_id": {"type": "integer", "minimum": 1}, "include_archived": {"type": "boolean"}}, "required": ["node_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "aggregate_intel_by_topic",
            "description": "Return deterministic full-collection canonical node counts grouped by category and status.",
            "parameters": {"type": "object", "properties": {"category": {"type": "string"}}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_intel_timeline",
            "description": "Aggregate canonical knowledge by day, week, or month and optional first-seen date range.",
            "parameters": {"type": "object", "properties": {"bucket": {"type": "string", "enum": ["day", "week", "month"]}, "since": {"type": "string", "maxLength": 10}, "until": {"type": "string", "maxLength": 10}}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_intel_collection",
            "description": "Return complete matching counts and category aggregates plus a bounded sample of canonical summaries. Clearly report sample coverage; never claim every node was read when sample_count is smaller than matching_canonical_nodes.",
            "parameters": {"type": "object", "properties": {"category": {"type": "string"}, "query": {"type": "string", "maxLength": 200}, "since": {"type": "string", "maxLength": 10}, "until": {"type": "string", "maxLength": 10}, "include_archived": {"type": "boolean"}, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_knowledge_usage",
            "description": "Report bounded observed usage events. Retrieved means retrieved only; it does not imply cited, applied, or helpful.",
            "parameters": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 90}}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_knowledge_dependencies",
            "description": "Inspect a canonical node's stored source references, facts, related entities, and known vector-sync ledger relationship. Unknown dependency stores are reported explicitly.",
            "parameters": {"type": "object", "properties": {"node_id": {"type": "integer", "minimum": 1}}, "required": ["node_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_retention_candidates",
            "description": "Run a read-only TTL review. It may recommend reversible archive review but never archives or deletes records.",
            "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_intel_crawl",
            "description": "Run the resource-guarded autonomous news/silicon/AI/campus/gaming crawler and merge new canonical nodes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "categories": {"type": "array", "items": {"type": "string"}},
                    "force": {"type": "boolean"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_watchlist",
            "description": "List, add, or toggle personal watchlist alert triggers (e.g., DDR5/SSD prices, DeepSeek releases, Fedora/VPS limits).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "add", "toggle"]},
                    "label": {"type": "string"},
                    "kind": {"type": "string", "enum": ["topic", "disk_gb", "ram_pct"]},
                    "pattern": {"type": "string"},
                    "threshold": {"type": "number"},
                    "id": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crawl_custom_topic",
            "description": "On-demand focused search, firewall verification, and merge into Canonical Intel Nodes for any custom topic requested by Bleu.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Specific topic query e.g. 'DDR5 6000 CL30 price' or 'ROCm Fedora'"},
                    "category": {"type": "string", "enum": ["silicon", "ai_ml", "campus", "gaming", "weather_commute", "infra_security"]},
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_second_brain",
            "description": "Search Bleu's indexed Second Brain, Obsidian Markdown notes, and uploaded UNDIRA lecture PDFs using FTS5.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic, course code, keyword, or tag to search in local notes"},
                    "limit": {"type": "integer", "description": "Max note matches (1-15)"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_pocketdock_tasks",
            "description": "List, add, or complete Bleu's PocketDock tasks.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "add", "complete"]},
                    "title": {"type": "string"},
                    "priority": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_deep_research",
            "description": (
                "Run AOI Deep Research Agent on a topic: combines local Qdrant/Second Brain memory, "
                "live Google News web evidence, and arXiv academic papers into a cited Markdown dossier "
                "saved to Second Brain + Qdrant."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Research topic or technical question"},
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "digest_url",
            "description": (
                "Distill a YouTube, TikTok, or web article URL into a 5-bullet Watch-Later TL;DR "
                "and automatically save it to Bleu's Second Brain and Qdrant vector memory."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https URL to digest"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browse_page",
            "description": (
                "Open a public webpage in an isolated, SSRF-protected headless browser when static HTTP fetching "
                "cannot render JavaScript content. Honestly reports if headless browser is unavailable."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https URL to render"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_web_cache_stats",
            "description": (
                "Inspect AOI Web Intelligence runtime capabilities (configured search providers, browser availability, "
                "daily budgets) and persistent cache statistics (hit rates, HTTP 304 revalidations, cached pages)."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

from artifacts.models import ArtifactSpec

_ARTIFACT_SPEC_SCHEMA = ArtifactSpec.model_json_schema()
_ARTIFACT_SPEC_DEFS = {
    **_ARTIFACT_SPEC_SCHEMA.pop("$defs", {}),
    "ArtifactSpec": _ARTIFACT_SPEC_SCHEMA,
}


def _artifact_tool_schema(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    parameters: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
        "$defs": _ARTIFACT_SPEC_DEFS,
    }
    return {"type": "function", "function": {"name": name, "description": description, "parameters": parameters}}


FRIDAY_TOOL_SCHEMAS.extend(
    [
        _artifact_tool_schema(
            "create_artifact",
            "Create and validate a real native file, then return its saved metadata. Do not claim success unless this tool returns ok=true.",
            {"spec": {"$ref": "#/$defs/ArtifactSpec"}},
            ["spec"],
        ),
        _artifact_tool_schema(
            "revise_artifact",
            "Create a revised artifact as a new parent-linked version. Use an artifact ID from the current conversation, never invent one.",
            {
                "artifact_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{24}$"},
                "spec": {"$ref": "#/$defs/ArtifactSpec"},
            },
            ["artifact_id", "spec"],
        ),
        _artifact_tool_schema(
            "convert_artifact",
            "Convert an existing artifact using its extractable content and save a linked version. Unsupported conversions return an explicit error.",
            {
                "artifact_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{24}$"},
                "target_format": {"type": "string", "enum": [item.value for item in __import__("artifacts.models", fromlist=["ArtifactFormat"]).ArtifactFormat]},
            },
            ["artifact_id", "target_format"],
        ),
        _artifact_tool_schema(
            "deliver_artifact",
            "Send an existing artifact only after Bleu explicitly asks to send it. This action has an external side effect.",
            {
                "artifact_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{24}$"},
                "caption": {"type": "string", "maxLength": 1000},
            },
            ["artifact_id"],
        ),
        _artifact_tool_schema(
            "get_artifact_capabilities",
            "Check which artifact formats and operations are available on this AOI Bridge instance.",
            {},
            [],
        ),
    ]
)


_CITY_ALIASES: dict[str, str] = {
    "jogja": "Yogyakarta",
    "yogya": "Yogyakarta",
    "diy": "Yogyakarta",
    "jkt": "Jakarta",
    "bdg": "Bandung",
    "sby": "Surabaya",
    "smg": "Semarang",
    "solo": "Surakarta",
}

_WMO_CODES: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm with hail",
}

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
}


def _is_safe_public_url(raw_url: str) -> tuple[bool, str]:
    try:
        parsed = urllib.parse.urlparse(raw_url.strip())
    except ValueError:
        return False, "Invalid URL"
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False, "Only http/https URLs with hostname are allowed"
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local"):
        return False, "Private/loopback hosts are blocked for web_fetch"
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
            ):
                return False, f"Non-public address blocked ({ip_str})"
    except OSError:
        return False, f"DNS resolution failed for {host}"
    return True, raw_url.strip()


def _decode_bing_url(href: str) -> str:
    unescaped = html_lib.unescape(href)
    if "bing.com/ck/a" not in unescaped:
        return unescaped
    try:
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(unescaped).query)
        u_param = (qs.get("u") or [""])[0]
        if u_param.startswith("a1"):
            b64 = u_param[2:]
            b64 += "=" * ((4 - len(b64) % 4) % 4)
            return base64.urlsafe_b64decode(b64).decode("utf-8", errors="ignore") or unescaped
    except Exception:
        pass
    return unescaped


def _clean_html_text(raw: str, max_chars: int = 5500) -> tuple[str, str]:
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, flags=re.I | re.S)
    title = re.sub(r"\s+", " ", html_lib.unescape(title_m.group(1))).strip() if title_m else ""
    stripped = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    cleaned = re.sub(r"\s+", " ", html_lib.unescape(stripped)).strip()
    return title, cleaned[:max_chars]


async def _fetch_weather_city(client: httpx.AsyncClient, raw_city: str) -> dict[str, Any]:
    norm = raw_city.strip()
    canonical = _CITY_ALIASES.get(norm.lower(), norm)
    # 1. Primary: Open-Meteo Geocoding + Forecast (fast, worldwide, keyless)
    try:
        geo = await client.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": canonical, "count": 1, "format": "json"},
        )
        if geo.status_code == 200:
            results = (geo.json() or {}).get("results") or []
            if results:
                loc = results[0]
                lat, lon = loc["latitude"], loc["longitude"]
                fc = await client.get(
                    "https://api.open-meteo.com/v1/forecast",
                    params={
                        "latitude": lat,
                        "longitude": lon,
                        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                        "hourly": "precipitation_probability,temperature_2m",
                        "forecast_days": 1,
                        "timezone": "Asia/Jakarta",
                    },
                )
                if fc.status_code == 200:
                    j = fc.json()
                    cur = j.get("current") or {}
                    probs = (j.get("hourly") or {}).get("precipitation_probability") or []
                    temps = (j.get("hourly") or {}).get("temperature_2m") or []
                    wcode = int(cur.get("weather_code") or 0)
                    return {
                        "location": f"{loc.get('name')}, {loc.get('admin1') or ''}, {loc.get('country') or ''}".replace(", ,", ",").strip(", "),
                        "source": "open-meteo",
                        "temp_c": cur.get("temperature_2m"),
                        "feels_like_c": cur.get("apparent_temperature"),
                        "humidity_pct": cur.get("relative_humidity_2m"),
                        "precipitation_mm": cur.get("precipitation"),
                        "wind_kmh": cur.get("wind_speed_10m"),
                        "condition": _WMO_CODES.get(wcode, f"WMO {wcode}"),
                        "max_rain_prob_today_pct": max(probs) if probs else None,
                        "temp_range_today_c": [min(temps), max(temps)] if temps else None,
                    }
    except (httpx.RequestError, ValueError, KeyError):
        pass

    # 2. Fallback: wttr.in JSON
    try:
        r = await client.get(f"https://wttr.in/{urllib.parse.quote(canonical)}?format=j1")
        if r.status_code == 200:
            j = r.json()
            cur = (j.get("current_condition") or [{}])[0]
            w0 = ((j.get("weather") or [{}])[0].get("hourly") or [{}])[0]
            return {
                "location": canonical,
                "source": "wttr.in",
                "temp_c": cur.get("temp_C"),
                "feels_like_c": cur.get("FeelsLikeC"),
                "condition": ((cur.get("weatherDesc") or [{}])[0]).get("value"),
                "humidity_pct": cur.get("humidity"),
                "chance_of_rain_pct": w0.get("chanceofrain"),
            }
    except (httpx.RequestError, ValueError) as exc:
        return {"location": canonical, "error": type(exc).__name__}

    return {"location": canonical, "error": "Location not found"}


_RADAR_MEM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_RADAR_CACHE_TTL_SEC = 240.0


async def _get_fast_radar(store: SnapshotStore, force: bool = False) -> dict[str, Any]:
    import time as _t

    ws_key = str(store.workspace_dir)
    now = _t.monotonic()
    cached = _RADAR_MEM_CACHE.get(ws_key)
    if not force and cached is not None and (now - cached[0]) < _RADAR_CACHE_TTL_SEC:
        return cached[1]
    svc = LiveTelemetryService(store.workspace_dir)
    radar = await svc.sync_radar(force=bool(force))
    _RADAR_MEM_CACHE[ws_key] = (now, radar)
    return radar


async def _web_search_live(query: str, focus: str = "general") -> dict[str, Any]:
    """Query Google News RSS + Bing Web + HackerNews in parallel without blocked domains."""
    q_enc = urllib.parse.quote_plus(query)
    is_id = any(w in query.lower() for w in ("hari ini", "cuaca", "jogja", "jakarta", "indonesia", "harga", "terbaru", "jadwal"))
    gnews_url = (
        f"https://news.google.com/rss/search?q={q_enc}&hl=id&gl=ID&ceid=ID:id"
        if is_id
        else f"https://news.google.com/rss/search?q={q_enc}&hl=en-US&gl=US&ceid=US:en"
    )
    bing_url = f"https://www.bing.com/search?q={q_enc}"
    hn_url = f"https://hn.algolia.com/api/v1/search?query={q_enc}&hitsPerPage=4"

    web_results: list[dict[str, str]] = []
    news_results: list[dict[str, str]] = []
    tech_discussions: list[dict[str, str]] = []

    async with httpx.AsyncClient(timeout=7.0, follow_redirects=True, headers=_BROWSER_HEADERS) as client:
        async def _do_bing() -> None:
            try:
                r = await client.get(bing_url)
                if r.status_code == 200:
                    matches = re.findall(
                        r'<li class="b_algo"[^>]*>.*?<h2[^>]*><a[^>]*href="([^"]+)"[^>]*>(.*?)</a></h2>.*?<p[^>]*>(.*?)</p>',
                        r.text,
                        flags=re.S,
                    )
                    for raw_u, raw_t, raw_s in matches[:6]:
                        title = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_t)).strip()
                        snippet = re.sub(r"<[^>]+>", "", html_lib.unescape(raw_s)).strip()
                        url = _decode_bing_url(raw_u)
                        if title and url:
                            web_results.append({"title": title, "url": url, "snippet": snippet[:260]})
            except httpx.RequestError:
                pass

        async def _do_gnews() -> None:
            try:
                r = await client.get(gnews_url)
                if r.status_code == 200:
                    root = ET.fromstring(r.text)
                    for item in root.findall(".//item")[:6]:
                        title = (item.findtext("title") or "").strip()
                        link = (item.findtext("link") or "").strip()
                        pub = (item.findtext("pubDate") or "").strip()
                        if title and link:
                            news_results.append({"title": title, "url": link, "published_at": pub})
            except (httpx.RequestError, ET.ParseError):
                pass

        async def _do_hn() -> None:
            if focus == "news" and is_id:
                return
            try:
                r = await client.get(hn_url)
                if r.status_code == 200:
                    for hit in (r.json() or {}).get("hits", [])[:4]:
                        t = str(hit.get("title") or "").strip()
                        u = str(hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}").strip()
                        if t:
                            tech_discussions.append({"title": t, "url": u, "points": str(hit.get("points") or 0)})
            except (httpx.RequestError, ValueError):
                pass

        await asyncio.gather(_do_bing(), _do_gnews(), _do_hn())

    return {
        "query": query,
        "web_results": web_results,
        "news_results": news_results,
        "tech_discussions": tech_discussions,
    }


def _llm_subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    cfg = resolve_provider_config()
    if cfg.get("base_url"):
        env["FRIDAY_LLM_BASE_URL"] = str(cfg["base_url"])
    if cfg.get("api_key"):
        env["FRIDAY_LLM_API_KEY"] = str(cfg["api_key"])
    models = cfg.get("models") or []
    if models:
        env["FRIDAY_LLM_MODEL"] = str(models[0])
    return env


async def _exec_allowlisted_cli(
    workspace_dir: Path,
    bin_name: str,
    args: list[str],
    timeout: float = 20.0,
) -> tuple[int, str, str]:
    local_bin = workspace_dir / "bin" / bin_name
    exe = str(local_bin) if local_bin.is_file() else (shutil.which(bin_name) or bin_name)
    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_llm_subprocess_env(),
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return (
            int(proc.returncode or 0),
            out_b.decode("utf-8", errors="replace").strip(),
            err_b.decode("utf-8", errors="replace").strip(),
        )
    except (FileNotFoundError, asyncio.TimeoutError) as exc:
        return 1, "", str(exc)


async def execute_friday_tool(
    name: str,
    raw_arguments: str | dict[str, Any] | None,
    store: SnapshotStore,
    *,
    artifact_service: Any | None = None,
    conversation_id: str | None = None,
    turn_id: str | None = None,
) -> str:
    """Execute one allowlisted tool cleanly and return compact JSON string."""
    args: dict[str, Any] = {}
    if isinstance(raw_arguments, dict):
        args = raw_arguments
    elif isinstance(raw_arguments, str) and raw_arguments.strip():
        try:
            parsed = json.loads(raw_arguments)
            if isinstance(parsed, dict):
                args = parsed
        except json.JSONDecodeError:
            args = {}

    try:
        if name in {
            "create_artifact",
            "revise_artifact",
            "convert_artifact",
            "deliver_artifact",
            "get_artifact_capabilities",
        }:
            service = artifact_service() if callable(artifact_service) else artifact_service
            if service is None:
                return json.dumps({"ok": False, "error": "Artifact service is unavailable."})
            if name == "get_artifact_capabilities":
                return json.dumps(
                    {"ok": True, "capabilities": service.capabilities().model_dump(mode="json")},
                    ensure_ascii=False,
                )
            if name == "deliver_artifact":
                artifact_id = str(args.get("artifact_id") or "")
                record = service.get(artifact_id)
                if record is None:
                    return json.dumps({"ok": False, "error": "Artifact not found."})
                if record.status.value != "complete":
                    return json.dumps({"ok": False, "error": "Artifact is not ready for delivery."})
                artifact_path = service.store.resolve_path(record.id)
                if artifact_path is None:
                    return json.dumps({"ok": False, "error": "Artifact file is unavailable."})
                if store is None:
                    return json.dumps({"ok": False, "error": "Friday operations storage is unavailable."})
                from ops_engine import OpsEngine

                telegram = OpsEngine(store.workspace_dir, auto_init=False)
                result = await telegram.send_telegram_document(
                    artifact_path,
                    filename=record.filename,
                    artifact_id=record.id,
                    caption=str(args.get("caption") or "").strip() or None,
                )
                return json.dumps(result, ensure_ascii=False)
            if not turn_id or not conversation_id and name == "create_artifact":
                return json.dumps({"ok": False, "error": "Server turn context is missing; no artifact was created."})
            if name == "create_artifact":
                from artifacts.models import ArtifactSpec

                record = await asyncio.to_thread(
                    service.create,
                    ArtifactSpec.model_validate(args.get("spec")),
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                )
            elif name == "revise_artifact":
                from artifacts.models import ArtifactSpec

                record = await asyncio.to_thread(
                    service.revise,
                    str(args.get("artifact_id") or ""),
                    ArtifactSpec.model_validate(args.get("spec")),
                    turn_id=turn_id,
                )
            else:
                record = await asyncio.to_thread(
                    service.convert,
                    str(args.get("artifact_id") or ""),
                    str(args.get("target_format") or ""),
                    turn_id=turn_id,
                )
            return json.dumps({"ok": True, "artifact": record.model_dump(mode="json")}, ensure_ascii=False)

        if name == "rollback_learning_batch":
            return json.dumps(
                {"ok": False, "error": "Batch rollback requires an explicit authenticated API action."},
                ensure_ascii=False,
            )

        if name == "check_all_devices_health":
            return json.dumps(await probe_device_ecosystem(DEFAULT_NODES), ensure_ascii=False)

        if name == "control_fedora":
            action = str(args.get("action") or "").strip()
            if _is_test_or_disabled():
                return json.dumps({"ok": True, "action": action, "simulated": True, "glass_url": GLASS_MUTLAK_URL})

            if action == "battery_status":
                bats = []
                for b in sorted(Path("/sys/class/power_supply").glob("BAT*")):
                    try:
                        bats.append(
                            {
                                "name": b.name,
                                "capacity_pct": int((b / "capacity").read_text().strip()),
                                "status": (b / "status").read_text().strip(),
                            }
                        )
                    except OSError:
                        pass
                return json.dumps({"ok": True, "batteries": bats, "host": collect_host_metrics()})

            cmd = FEDORA_ALLOWLISTED_COMMANDS.get(action)
            if not cmd:
                return json.dumps({"ok": False, "error": f"Action '{action}' is not allowlisted for fedora"})

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=6.0)
            stdout = out_b.decode("utf-8", errors="replace").strip()
            stderr = err_b.decode("utf-8", errors="replace").strip()
            if action == "top_processes":
                stdout = "\n".join(stdout.splitlines()[:12])

            res: dict[str, Any] = {
                "ok": proc.returncode == 0,
                "action": action,
                "stdout": stdout[:1800],
                "stderr": stderr[:400],
            }
            if action.startswith("glass_"):
                res["glass_url"] = GLASS_MUTLAK_URL
            return json.dumps(res, ensure_ascii=False)

        if name == "control_desktop_pc":
            action = str(args.get("action") or "").strip()
            target = str(args.get("target") or "").strip() or None
            allowed_pc = {"pc_stats", "pc_launch", "pc_kill", "pc_lock", "pc_sleep"}
            if action not in allowed_pc:
                return json.dumps({"ok": False, "error": f"Disallowed PC action '{action}'"})
            if action == "pc_launch" and (not target or target not in PC_LAUNCH_APPS):
                return json.dumps({"ok": False, "error": f"Allowed launch apps: {sorted(PC_LAUNCH_APPS)}"})
            if action == "pc_kill" and (not target or target not in PC_KILL_PROCESSES):
                return json.dumps({"ok": False, "error": f"Allowed kill processes: {sorted(PC_KILL_PROCESSES)}"})

            if _is_test_or_disabled():
                return json.dumps({"ok": True, "node": "DESKTOP-8M96RAT", "action": action, "target": target, "simulated": True})

            nodes = await probe_tailscale_nodes(DEFAULT_NODES)
            pc = next((n for n in nodes if n.get("name") == "DESKTOP-8M96RAT"), None)
            if not pc or not pc.get("online"):
                return json.dumps(
                    {
                        "ok": False,
                        "online": False,
                        "last_seen": pc.get("last_seen") if pc else None,
                        "error": "DESKTOP-8M96RAT is currently offline on Tailscale.",
                    }
                )
            oc_bin = _find_openclaw_bin()
            if not oc_bin:
                return json.dumps({"ok": False, "error": "openclaw binary unavailable for Windows RPC"})
            cmd = [oc_bin, "nodes", "run", "--node", "DESKTOP-8M96RAT", action]
            if target:
                cmd.append(target)
            proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            return json.dumps(
                {
                    "ok": proc.returncode == 0,
                    "stdout": out_b.decode("utf-8", errors="replace").strip()[:1600],
                    "stderr": err_b.decode("utf-8", errors="replace").strip()[:400],
                }
            )

        if name == "set_tactical_protocol":
            mode = str(args.get("mode") or "normal").strip().lower()
            if mode not in ALLOWED_PROTOCOLS:
                return json.dumps({"ok": False, "error": f"Invalid protocol '{mode}'"})
            hours_raw = args.get("hours")
            hours = float(hours_raw) if hours_raw is not None else None
            proto = store.set_protocol_overlay(mode, hours=hours)
            return json.dumps({"ok": True, "protocol": proto}, ensure_ascii=False)

        if name == "run_friday_doctor":
            svc = LiveTelemetryService(store.workspace_dir)
            if bool(args.get("heal")):
                res = await svc.heal_doctor()
            else:
                radar = await svc.sync_radar(force=True)
                res = radar.get("doctor") or {"error": radar.get("errors", {}).get("doctor", "unavailable")}
            return json.dumps(res, ensure_ascii=False)

        if name == "run_sentinel_scan":
            if _is_test_or_disabled():
                return json.dumps({"ok": True, "simulated": True, "nodes_checked": len(DEFAULT_NODES)})
            local_ss_proc = await asyncio.create_subprocess_exec(
                "ss", "-tulpnH", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            vps_auth_proc = await asyncio.create_subprocess_exec(
                "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "-o", "StrictHostKeyChecking=no",
                "ubuntu@100.111.24.88",
                "ss -tulpnH | head -n 20; echo '---AUTH---'; journalctl -u ssh -n 80 --no-pager 2>/dev/null | grep -iE 'Failed|Invalid' | wc -l || true",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            (ss_out, _), (vps_out, _), nodes = await asyncio.gather(
                asyncio.wait_for(local_ss_proc.communicate(), timeout=3.0),
                asyncio.wait_for(vps_auth_proc.communicate(), timeout=5.0),
                probe_tailscale_nodes(DEFAULT_NODES),
            )
            return json.dumps(
                {
                    "tailnet_nodes": [{"name": n["name"], "ip": n["ip"], "online": n["online"]} for n in nodes],
                    "fedora_listening_sample": ss_out.decode("utf-8", errors="replace").splitlines()[:15],
                    "vps_perimeter_probe": vps_out.decode("utf-8", errors="replace").strip(),
                },
                ensure_ascii=False,
            )

        if name == "web_search":
            query = str(args.get("query") or "").strip()
            focus = str(args.get("focus") or "general").strip()
            if not query:
                return json.dumps({"error": "query is required"})
            if _is_test_or_disabled():
                return json.dumps({"query": query, "web_results": [], "news_results": [], "simulated": True})
            from web_intelligence import WebIntelligenceEngine

            we = WebIntelligenceEngine(store.workspace_dir, auto_init=False)
            cat_map = {"general": "general", "news": "news", "tech": "docs"}
            res = await we.search(query, category=cat_map.get(focus, "general"), limit=8)
            return json.dumps(res, ensure_ascii=False)

        if name == "fetch_webpage":
            raw_url = str(args.get("url") or "").strip()
            from web_intelligence import WebIntelligenceEngine, validate_public_url

            ok_url, info = validate_public_url(raw_url)
            if not ok_url:
                return json.dumps({"ok": False, "error": info, "blocked": True})
            if _is_test_or_disabled():
                return json.dumps({"ok": True, "url": info, "simulated": True})
            we = WebIntelligenceEngine(store.workspace_dir, auto_init=False)
            res = await we.fetch_url(info, allow_browser_escalation=True, max_chars=7500)
            return json.dumps(res, ensure_ascii=False)

        if name == "browse_page":
            raw_url = str(args.get("url") or "").strip()
            from web_intelligence import WebIntelligenceEngine

            we = WebIntelligenceEngine(store.workspace_dir, auto_init=False)
            res = await we.browse_page(raw_url, max_chars=7500)
            return json.dumps(res, ensure_ascii=False)

        if name == "get_web_cache_stats":
            from web_intelligence import WebIntelligenceEngine

            we = WebIntelligenceEngine(store.workspace_dir, auto_init=False)
            return json.dumps(
                {"capabilities": we.get_capabilities(), "cache": we.get_cache_stats()},
                ensure_ascii=False,
            )

        if name == "research_grounded":
            query = str(args.get("query") or "").strip()
            if not query:
                return json.dumps({"error": "query is required"})
            if _is_test_or_disabled():
                return json.dumps({"query": query, "simulated": True})
            rc, out, err = await _exec_allowlisted_cli(store.workspace_dir, "friday-research", [query, "--json"], timeout=16.0)
            if rc == 0 and out:
                return out[:6000]
            return json.dumps({"error": err or f"friday-research exited {rc}"})

        if name == "check_commute_weather":
            raw_loc = str(args.get("location") or "").strip()
            if _is_test_or_disabled():
                return json.dumps({"location": raw_loc or "Bekasi <-> Cikarang", "simulated": True})
            async with httpx.AsyncClient(timeout=6.0, headers=_BROWSER_HEADERS) as client:
                loc_low = raw_loc.lower()
                is_broad = (
                    not loc_low
                    or loc_low in {
                        "sekitar",
                        "indonesia",
                        "hari ini",
                        "all",
                        "semua",
                        "jabodetabek",
                        "nasional",
                        "cuaca hari ini",
                        "cuaca indonesia",
                    }
                    or any(
                        tok in loc_low
                        for tok in ("sekitar", "semua", "nasional", "seluruh")
                    )
                )
                if not is_broad:
                    return json.dumps(await _fetch_weather_city(client, raw_loc), ensure_ascii=False)
                bekasi, cikarang, jakarta, bandung, jogja = await asyncio.gather(
                    _fetch_weather_city(client, "Bekasi"),
                    _fetch_weather_city(client, "Cikarang"),
                    _fetch_weather_city(client, "Jakarta Barat"),
                    _fetch_weather_city(client, "Bandung"),
                    _fetch_weather_city(client, "Yogyakarta"),
                )
            return json.dumps(
                {
                    "priority_around_bleu": {
                        "route": "Jl. Raya Pekayon 25, Bekasi <-> Cikarang Utara <-> UNDIRA Jakarta",
                        "pekayon_bekasi": bekasi,
                        "cikarang": cikarang,
                        "undira_jakarta_barat": jakarta,
                    },
                    "indonesia_major_cities": {
                        "bandung": bandung,
                        "yogyakarta": jogja,
                    },
                },
                ensure_ascii=False,
            )

        if name == "get_gaming_deals":
            hero = str(args.get("dota_hero") or "").strip()
            radar = await _get_fast_radar(store, force=bool(args.get("refresh")))
            out: dict[str, Any] = {
                "deals": ((radar.get("gaming") or {}).get("deals") or [])[:10],
                "error": radar.get("errors", {}).get("gaming"),
            }
            if hero and not _is_test_or_disabled():
                rc, dota_out, _ = await _exec_allowlisted_cli(
                    store.workspace_dir, "gameradar", ["dota", "--hero", hero, "--json"], timeout=10.0
                )
                if rc == 0 and dota_out:
                    out["dota_guide"] = dota_out[:2500]
            return json.dumps(out, ensure_ascii=False)

        if name == "get_github_trending":
            lang = str(args.get("language") or "").strip()
            if lang and not _is_test_or_disabled():
                rc, out, err = await _exec_allowlisted_cli(
                    store.workspace_dir, "ghradar", ["trending", "--lang", lang, "--json"], timeout=14.0
                )
                if rc == 0 and out:
                    return out[:5000]
                return json.dumps({"error": err or f"ghradar exited {rc}"})
            radar = await _get_fast_radar(store, force=bool(args.get("refresh")))
            gh = radar.get("github") or {"error": radar.get("errors", {}).get("github", "unavailable")}
            if isinstance(gh, dict) and isinstance(gh.get("repos"), list):
                gh = {**gh, "repos": gh["repos"][:8]}
            return json.dumps(gh, ensure_ascii=False)

        if name == "get_campus_schedule":
            from campus_engine import build_campus_briefing

            date_query = str(args.get("date_query") or "").strip()
            force_refresh = bool(args.get("refresh"))
            campus_raw = store.get_campus()

            # Auto-refresh if cache is missing or older than 90 minutes (live VPS only)
            cache_stale = False
            if not campus_raw:
                cache_stale = True
            else:
                cache_path = store.workspace_dir / "campus_cache.json"
                if cache_path.is_file():
                    try:
                        age_sec = time.time() - cache_path.stat().st_mtime
                        if age_sec > 5400:
                            cache_stale = True
                    except OSError:
                        pass

            if (force_refresh or cache_stale) and not _is_test_or_disabled():
                rc, out, _err = await _exec_allowlisted_cli(
                    store.workspace_dir, "kulon", ["json"], timeout=12.0
                )
                if rc == 0 and out.strip():
                    try:
                        parsed = json.loads(out)
                        if isinstance(parsed, dict) and parsed.get("courses"):
                            campus_raw = parsed
                    except json.JSONDecodeError:
                        pass

            if not campus_raw:
                radar = await _get_fast_radar(store, force=force_refresh)
                campus_raw = radar.get("campus") or store.get_campus()

            if not isinstance(campus_raw, dict):
                return json.dumps(
                    {
                        "ok": False,
                        "synced": False,
                        "error": "Kulon schedule not synced locally yet. Run kulon sync.",
                    },
                    ensure_ascii=False,
                )

            briefing = build_campus_briefing(campus_raw, query=date_query)
            return json.dumps(briefing, ensure_ascii=False)

        if name == "search_media":
            from media_engine import search_media

            q = str(args.get("query") or "").strip()
            plat = str(args.get("platform") or "all").strip().lower()
            rec = str(args.get("recency") or "any").strip().lower()
            srt = str(args.get("sort_by") or "relevance").strip().lower()
            lim = int(args.get("limit") or 5)
            out = await search_media(q, platform=plat, limit=lim, recency=rec, sort_by=srt)
            return json.dumps(out, ensure_ascii=False)

        if name == "analyze_media":
            from media_engine import analyze_media

            target_url = str(args.get("url") or "").strip()
            question = str(args.get("question") or "Explain what this video or audio is about in detail.").strip()
            out = await analyze_media(target_url, question=question)
            return json.dumps(out, ensure_ascii=False)

        if name == "run_domino_sim":
            scenario = str(args.get("scenario") or "").strip()
            if not scenario:
                return json.dumps({"error": "scenario is required"})
            chains = store.predict_chain(scenario)
            if _is_test_or_disabled():
                return json.dumps({"scenario": scenario, "chains": chains, "simulated": True}, ensure_ascii=False)
            rc, out, _ = await _exec_allowlisted_cli(store.workspace_dir, "friday-sim", [scenario, "--json"], timeout=22.0)
            if rc == 0 and out:
                return out[:5000]
            return json.dumps({"scenario": scenario, "chains": chains}, ensure_ascii=False)

        if name == "run_adversarial_council":
            topic = str(args.get("topic") or "").strip()
            if not topic:
                return json.dumps({"error": "topic is required"})
            if _is_test_or_disabled():
                return json.dumps({"topic": topic, "simulated": True})
            rc, out, err = await _exec_allowlisted_cli(store.workspace_dir, "friday-council", [topic, "--json"], timeout=30.0)
            if rc == 0 and out:
                return out[:6000]
            return json.dumps({"error": err or f"friday-council exited {rc}"})

        if name == "manage_friday_memory":
            action = str(args.get("action") or "search").lower()
            if action == "search":
                q = str(args.get("query") or "").strip()
                graph = store.get_memory_graph(q=q)
                matched_ids = set(graph.get("matched_rule_ids") or [])
                rules = [r for r in (graph.get("rules") or []) if not matched_ids or r.get("id") in matched_ids]
                return json.dumps(
                    {
                        "query": q,
                        "rules": rules[:6],
                        "causal_cascades": store.predict_chain(q) if q else [],
                        "skills_count": len(graph.get("skills") or []),
                    },
                    ensure_ascii=False,
                )
            if action == "link_edge":
                cause = str(args.get("cause") or "").strip()
                rel = str(args.get("relation") or "influences").strip()
                effect = str(args.get("effect") or "").strip()
                conf = float(args.get("confidence") if args.get("confidence") is not None else 0.85)
                if not cause or not effect:
                    return json.dumps({"ok": False, "error": "cause and effect are required"})
                edge = store.link_overlay(cause, rel, effect, conf)
                return json.dumps({"ok": True, "edge": edge}, ensure_ascii=False)
            if action == "forget":
                return json.dumps(
                    {"ok": False, "error": "Memory deletion requires an explicit authenticated API action."}
                )
            if action == "log_note":
                note = str(args.get("note") or "").strip()
                if not note:
                    return json.dumps({"ok": False, "error": "note is required"})
                now_ms = int(time.time() * 1000)
                stamp = datetime.now(WIB).strftime("%Y-%m-%d %H:%M WIB")
                edge = store.link_overlay("bleu_daily_log", "recorded", f"{stamp}: {note}", 0.95)
                return json.dumps({"ok": True, "logged_at": stamp, "note": note, "edge": edge, "ts": now_ms}, ensure_ascii=False)
            return json.dumps({"ok": False, "error": f"Unknown memory action '{action}'"})

        if name == "query_intel_nodes":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            q = str(args.get("query") or "").strip() or None
            cat = str(args.get("category") or "").strip() or None
            page = ie.browse_nodes(category=cat, query=q, limit=10)
            nodes = page["items"]
            ie.record_knowledge_usage([int(node["id"]) for node in nodes], source="query_intel_nodes")
            return json.dumps(
                {
                    "count": len(nodes), "nodes": nodes, "has_more": page["has_more"],
                    "query_results_complete": not page["has_more"],
                    "inventory_complete": False,
                    "note": "A top-N search result is not a complete inventory.",
                },
                ensure_ascii=False,
            )

        if name == "get_intel_statistics":
            from intel_engine import IntelEngine

            return json.dumps(IntelEngine(store.workspace_dir).get_knowledge_statistics(), ensure_ascii=False)

        if name == "get_intel_coverage":
            from intel_engine import IntelEngine

            return json.dumps(IntelEngine(store.workspace_dir).get_knowledge_coverage(), ensure_ascii=False)

        if name == "list_intel_nodes":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            page = ie.browse_nodes(
                query=str(args.get("query") or "").strip() or None,
                category=str(args.get("category") or "").strip() or None,
                status=str(args.get("status") or "").strip() or None,
                source=str(args.get("source") or "").strip() or None,
                lifecycle_class=str(args.get("lifecycle_class") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                include_archived=bool(args.get("include_archived", False)),
                include_expired=bool(args.get("include_expired", False)),
                limit=int(args.get("limit") or 50),
                after_id=int(args["after_id"]) if args.get("after_id") is not None else None,
            )
            ie.record_knowledge_usage([int(node["id"]) for node in page["items"]], source="list_intel_nodes")
            return json.dumps(page, ensure_ascii=False)

        if name == "list_acquired_articles":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            page = ie.browse_articles(
                query=str(args.get("query") or "").strip() or None,
                feed_id=str(args.get("feed_id") or "").strip() or None,
                category=str(args.get("category") or "").strip() or None,
                status=str(args.get("status") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                limit=int(args.get("limit") or 50),
                after_url_hash=str(args.get("after_url_hash") or "").strip() or None,
                include_content=bool(args.get("include_content", False)),
            )
            return json.dumps(page, ensure_ascii=False)

        if name == "get_intel_node":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            node = ie.get_node(int(args.get("node_id") or 0), include_archived=bool(args.get("include_archived", False)))
            if node:
                ie.record_knowledge_usage([int(node["id"])], source="get_intel_node")
            return json.dumps({"node": node, "ok": node is not None}, ensure_ascii=False)

        if name == "aggregate_intel_by_topic":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).aggregate_intel_by_topic(
                    category=str(args.get("category") or "").strip() or None
                ),
                ensure_ascii=False,
            )

        if name == "get_intel_timeline":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).get_intel_timeline(
                    bucket=str(args.get("bucket") or "month"),
                    since=str(args.get("since") or "").strip() or None,
                    until=str(args.get("until") or "").strip() or None,
                ),
                ensure_ascii=False,
            )

        if name == "summarize_intel_collection":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            result = ie.summarize_intel_collection(
                category=str(args.get("category") or "").strip() or None,
                query=str(args.get("query") or "").strip() or None,
                since=str(args.get("since") or "").strip() or None,
                until=str(args.get("until") or "").strip() or None,
                include_archived=bool(args.get("include_archived", False)),
                limit=int(args.get("limit") or 12),
            )
            ie.record_knowledge_usage([int(node["id"]) for node in result["sample_nodes"]], source="summarize_intel_collection")
            return json.dumps(result, ensure_ascii=False)

        if name == "get_knowledge_usage":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).get_knowledge_usage(days=int(args.get("days") or 30)),
                ensure_ascii=False,
            )

        if name == "get_knowledge_dependencies":
            from intel_engine import IntelEngine

            result = IntelEngine(store.workspace_dir).get_knowledge_dependencies(int(args.get("node_id") or 0))
            return json.dumps({"ok": result is not None, "dependencies": result}, ensure_ascii=False)

        if name == "review_retention_candidates":
            from intel_engine import IntelEngine

            return json.dumps(
                IntelEngine(store.workspace_dir).review_retention_candidates(limit=int(args.get("limit") or 50)),
                ensure_ascii=False,
            )

        if name == "trigger_intel_crawl":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            cats = args.get("categories") if isinstance(args.get("categories"), list) else None
            res = await ie.run_autonomous_cycle(categories=cats, force=bool(args.get("force")))
            return json.dumps(res, ensure_ascii=False)

        if name == "manage_watchlist":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            action = str(args.get("action") or "list").lower()
            if action == "list":
                return json.dumps({"watchlists": ie.get_status_snapshot()["watchlists"]}, ensure_ascii=False)
            if action == "add":
                lbl = str(args.get("label") or "").strip()
                pat = str(args.get("pattern") or "").strip()
                if not lbl or not pat:
                    return json.dumps({"ok": False, "error": "label and pattern required"})
                wl = ie.add_watchlist(lbl, str(args.get("kind") or "topic"), pat, args.get("threshold"))
                return json.dumps({"ok": True, "watchlist": wl}, ensure_ascii=False)
            if action == "toggle":
                wl = ie.toggle_watchlist(str(args.get("id") or ""), bool(args.get("enabled", True)))
                return json.dumps({"ok": wl is not None, "watchlist": wl}, ensure_ascii=False)
            return json.dumps({"ok": False, "error": f"Unknown watchlist action '{action}'"})

        if name == "crawl_custom_topic":
            from intel_engine import IntelEngine

            ie = IntelEngine(store.workspace_dir)
            topic_q = str(args.get("topic") or "").strip()
            cat_q = str(args.get("category") or "").strip() or None
            res = await ie.crawl_custom_topic(topic_q, cat_q)
            return json.dumps(res, ensure_ascii=False)

        if name == "search_second_brain":
            from brain_notes import SecondBrainStore

            sb = SecondBrainStore(store.workspace_dir, auto_init=False)
            q = str(args.get("query") or "").strip()
            lim = max(1, min(int(args.get("limit") or 6), 15))
            notes = sb.list_notes(query=q, limit=lim)
            return json.dumps(
                {
                    "ok": True,
                    "count": len(notes),
                    "notes": [
                        {
                            "id": n["id"],
                            "title": n["title"],
                            "folder": n["folder_label"],
                            "tags": n["tags"],
                            "excerpt": n["excerpt"],
                            "content": n["content"][:1800],
                            "updated_at": n["updated_at"],
                        }
                        for n in notes
                    ],
                },
                ensure_ascii=False,
            )

        if name == "manage_pocketdock_tasks":
            action = str(args.get("action") or "list").lower()
            pd_url = os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880").rstrip("/")
            pd_key = os.getenv("POCKETDOCK_API_KEY", "")
            headers = {"X-API-Key": pd_key} if pd_key else {}

            if action == "list":
                try:
                    async with httpx.AsyncClient(timeout=2.0) as client:
                        resp = await client.get(f"{pd_url}/api/v1/tasks", headers=headers)
                        if resp.status_code == 200:
                            data = resp.json()
                            tasks = data.get("tasks", data) if isinstance(data, dict) else data
                            return json.dumps({"source": "pocketdock", "tasks": tasks}, ensure_ascii=False)
                except (httpx.RequestError, ValueError):
                    pass
                return json.dumps(
                    {"source": "local_overlay", "tasks": store.list_ephemeral_tasks()},
                    ensure_ascii=False,
                )

            now_ms = int(time.time() * 1000)
            if action == "add":
                title = str(args.get("title") or "").strip()
                if not title:
                    return json.dumps({"error": "title is required for add"})
                prio = max(1, min(3, int(args.get("priority") or 2)))
                new_task = {
                    "id": str(uuid.uuid4()),
                    "title": title,
                    "notes": None,
                    "statusName": "TODO",
                    "priorityWeight": prio,
                    "dueAt": None,
                    "serializedTags": '["friday-chat"]',
                    "sourcePocketItemId": None,
                    "createdAt": now_ms,
                    "updatedAt": now_ms,
                    "completedAt": None,
                }
                applied, all_tasks = store.upsert_ephemeral_tasks([new_task])
                return json.dumps({"ok": True, "applied": applied, "tasks": all_tasks}, ensure_ascii=False)

            if action == "complete":
                title_q = str(args.get("title") or "").strip().lower()
                existing = store.list_ephemeral_tasks()
                match = next((t for t in existing if title_q and title_q in str(t.get("title", "")).lower()), None)
                if not match:
                    return json.dumps({"ok": False, "error": f"No task matching '{title_q}' found"})
                updated = {**match, "statusName": "DONE", "updatedAt": now_ms, "completedAt": now_ms}
                applied, all_tasks = store.upsert_ephemeral_tasks([updated])
                return json.dumps({"ok": True, "completed": match["title"], "tasks": all_tasks}, ensure_ascii=False)

            return json.dumps({"error": f"Unsupported action '{action}'"})

        if name == "run_deep_research":
            from brain_notes import SecondBrainStore
            from personal_os import PersonalOSEngine
            from vector_engine import VectorRecallEngine
            from web_intelligence import WebIntelligenceEngine

            we = WebIntelligenceEngine(store.workspace_dir, auto_init=False)
            sb = SecondBrainStore(store.workspace_dir, auto_init=False)
            ve = VectorRecallEngine(store.workspace_dir, auto_init=False)
            pos = PersonalOSEngine(store.workspace_dir, auto_init=False)
            res = await we.research_topic(
                topic=str(args.get("topic") or "").strip(),
                second_brain=sb,
                vector_engine=ve,
                personal_os=pos,
            )
            return json.dumps(res, ensure_ascii=False)

        if name == "digest_url":
            from brain_notes import SecondBrainStore
            from proactive_engine import ProactiveEngine
            from vector_engine import VectorRecallEngine

            pe = ProactiveEngine(store.workspace_dir, auto_init=False)
            sb = SecondBrainStore(store.workspace_dir, auto_init=False)
            ve = VectorRecallEngine(store.workspace_dir, auto_init=False)
            res = await pe.digest_url(
                url=str(args.get("url") or "").strip(),
                second_brain=sb,
                vector_engine=ve,
            )
            return json.dumps(res, ensure_ascii=False)

        return json.dumps({"error": f"Unknown tool '{name}'"})
    except Exception as exc:
        return json.dumps({"error": f"{type(exc).__name__}: {exc}"})
