"""Registered Friday tool JSON schemas, allowlisted device commands, and mutating tool policy."""

from __future__ import annotations

from typing import Any

from cli_runner import ALLOWED_PROTOCOLS, DEFAULT_NODES, PC_KILL_PROCESSES, PC_LAUNCH_APPS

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
        "manage_reminders",
        "manage_pocketdock_tasks",
        "manage_personal_os",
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
        "run_deep_research",
        "digest_url",
        "save_shared_content",
    }
)

FRIDAY_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "check_all_devices_health",
            "description": (
                "Inspect live telemetry across all devices: Fedora laptop (CPU, RAM, swap, disk, battery, media, volume, Glass :8443, top processes), "
                "OpenClaw VPS (100.103.133.90 Oracle Batam SSH uptime/RAM/disk/docker + /health), Monitor VPS (100.76.190.18 Beszel + Glances), "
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
                "Run an allowlisted command strictly on Bleu's Fedora Linux laptop (Glass remote desktop :8443, "
                "Fedora workspace, kulon-sync, Linux playerctl/wpctl/loginctl, top processes, battery). "
                "ONLY call when Bleu explicitly asks to target the Fedora laptop or when the request originates "
                "from Fedora Linux. NEVER use for Windows Desktop or Friday Notch requests — use desktop_action "
                "or control_desktop_pc instead."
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
                    "url": {"type": "string", "description": "Public http/https URL to read"},
                    "force_refresh": {
                        "type": "boolean",
                        "description": "Bypass the stored page cache and fetch the latest available copy.",
                    }
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "load_research_source",
            "description": "Reload the full bounded text for a source returned by research in this turn. Provide only its source_id; the current session is supplied by the server.",
            "parameters": {
                "type": "object",
                "properties": {"source_id": {"type": "string"}},
                "required": ["source_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_research_session",
            "description": "Check the current turn's research-session status and latest progress. The session is selected by the server.",
            "parameters": {"type": "object", "properties": {}, "required": []},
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
                "Check structured live/model-current weather and hourly forecasts for a named location, including BMKG forecasts where an Indonesian ADM4 area is known. "
                "Use origin and destination for commute weather; use departure_time/arrival_time only when supplied or explicitly requested. "
                "For official BMKG severe-weather warnings, set include_warnings=true; omit provinces for Jabodetabek, or pass explicit provinces. "
                "Omit location to check the Pekayon–Cikarang corridor. Set metadata_only=true to answer when weather data was last retrieved without network access. "
                "Results preserve provider disagreement, source timestamps, validity times, cache age, and unknown values."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {
                        "type": "string",
                        "description": "Any city, district, neighborhood, landmark, or saved alias (worldwide or Indonesia, e.g. 'Bandung', 'Waluya', 'Tokyo', 'London', 'home', 'kampus'). Ask for clarification when ambiguous; never infer 'here' without device location.",
                    },
                    "locations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of 2 to 12 arbitrary locations to compare side-by-side (e.g. ['Jakarta', 'Surabaya'] or ['Tokyo', 'Osaka', 'Kyoto']).",
                    },
                    "origin": {"type": "string", "description": "Commute/route origin."},
                    "destination": {"type": "string", "description": "Commute/route destination."},
                    "unit_system": {"type": "string", "enum": ["metric", "imperial"], "description": "Preferred unit system; defaults to metric (°C, km/h)."},
                    "departure_time": {"type": "string", "description": "Requested departure time in ISO 8601 with WIB offset."},
                    "arrival_time": {"type": "string", "description": "Requested arrival time in ISO 8601 with WIB offset; omit if unknown."},
                    "window_start": {"type": "string", "description": "Optional forecast window start in ISO 8601 with WIB offset."},
                    "window_end": {"type": "string", "description": "Optional forecast window end in ISO 8601 with WIB offset."},
                    "refresh": {"type": "boolean", "description": "Force provider revalidation when Bleu explicitly asks for a refresh/current verification."},
                    "include_warnings": {"type": "boolean", "description": "Retrieve official BMKG CAP nowcast warnings."},
                    "provinces": {"type": "array", "items": {"type": "string"}, "description": "Warning scope: Jabodetabek for the metro area, or explicit provinces such as DKI Jakarta, Jawa Barat, Banten."},
                    "metadata_only": {"type": "boolean", "description": "Read local structured weather-cache retrieval timestamps only; never contact weather providers."}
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
                "(e.g. 'hari ini', 'besok', 'lusa', 'senin', 'sabtu', 'minggu', '30 nov', 'minggu ini'). "
                "Also call for an explicit request to sync KULON on a device. Report the returned job state and cached data separately."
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
                        "description": "Request a cache refresh. Device sync is only queued for a direct user command.",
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
            "description": "Search and manage authorized personal facts and episodic memory using stable IDs. Tier 2 fact changes are reversible and require direct evidence or an explicit current user request. Tier 1 sensitive facts and the protected identity core cannot be changed here. Permanent deletion is never available as a model tool.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "search", "search_facts", "read_fact", "create_fact",
                            "correct_fact", "supersede_fact", "archive_fact", "restore_fact",
                            "search_episodes", "history", "recall_when", "consolidate",
                            "prospective_list", "link_edge", "link_episodes", "log_note"
                        ],
                    },
                    "query": {"type": "string"},
                    "fact_id": {"type": "integer"},
                    "fact": {"type": "string"},
                    "category": {"type": "string"},
                    "reason": {"type": "string"},
                    "episode_id": {"type": "string"},
                    "related_episode_id": {"type": "string"},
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
            "description": "Search Bleu's personal sources across AOI: conversations, tasks, staged links, Second Brain notes, projects, research dossiers and sessions, calendar events, generated artifacts, timeline, personal facts, indexed Google Drive, and hybrid semantic memory. This searches stored local data; Gmail is searched only through an explicit connected Gmail capability.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic, phrase, course code, or keyword to search across personal sources"},
                    "limit": {"type": "integer", "description": "Maximum results (1-15)"},
                    "mode": {"type": "string", "enum": ["exact", "hybrid", "semantic"], "description": "Search strategy; hybrid is the default"},
                    "sources": {"type": "array", "items": {"type": "string"}, "description": "Optional source-type filters such as conversation, task, note, saved_content, google_drive, calendar_event, google_calendar_event, web_research_session, or artifact"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_shared_content",
            "description": "Stage a URL, pasted excerpt, or note in the personal content inbox for review. It does not create a task or permanent memory. Use only when Bleu explicitly asks to save, bookmark, or keep shared content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "The URL, excerpt, or note Bleu asked to save (maximum 12000 characters)"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_aoi_schedule",
            "description": (
                "Read Bleu's current AOI calendar and PocketDock schedule for a bounded time range. Includes native AOI events, "
                "open task deadlines, campus schedule, and selected cached Google Calendar events with their source and sync freshness. "
                "This is read-only and does not write calendar items or personal memory. Use ISO 8601 with a timezone for exact ranges; "
                "Asia/Jakarta (+07:00) is the default when the requested range is a local date."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "start_iso": {"type": "string", "description": "Inclusive ISO 8601 start date-time or date"},
                    "end_iso": {"type": "string", "description": "Exclusive ISO 8601 end date-time or date"},
                    "limit": {"type": "integer", "description": "Maximum returned events (1-100); defaults to 50"},
                    "include_system": {"type": "boolean", "description": "Include recurring AOI automation windows when the user asks about automation schedules"},
                },
                "required": ["start_iso", "end_iso"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_reminders",
            "description": (
                "Manage Bleu's SINGLE canonical reminder system synchronized in real time across AOI Web, "
                "Friday Chat, Friday Desktop, PocketDock, and Telegram. "
                "Use this tool for ALL reminder requests: create, list, update, reschedule, ack, snooze, complete, "
                "cancel, recurrence (pause/resume/skip_next/modify_future), settings, and diagnostics. "
                "Supports categories (wake_up, personal, work, academic, health_habits, appointments, deadlines, finance, "
                "travel_commute, conditional, emergency), escalation policies, and explicit phone-ring opt-in "
                "(allow_phone_call=true ONLY when the user explicitly requests calling/ringing their phone). "
                "Never invent missing dates/times — ask a brief clarification if time is missing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "create",
                            "parse_nl",
                            "update",
                            "ack",
                            "snooze",
                            "complete",
                            "cancel",
                            "recurrence",
                            "settings",
                            "diagnostics",
                        ],
                    },
                    "natural_text": {"type": "string", "description": "Raw Indonesian/English reminder sentence for action='parse_nl'."},
                    "execute": {"type": "boolean", "description": "Whether action='parse_nl' should commit (default true) or only preview."},
                    "reminder_id": {"type": "string", "description": "Canonical reminder ID for update/ack/snooze/complete/cancel/recurrence."},
                    "title": {"type": "string", "description": "Reminder title or search phrase to resolve target reminder."},
                    "description": {"type": "string", "description": "Optional extra reminder context."},
                    "scheduled_at": {"type": "string", "description": "ISO 8601 datetime with offset (e.g. 2026-12-22T07:00:00+07:00)."},
                    "timezone": {"type": "string", "description": "IANA timezone (default Asia/Jakarta)."},
                    "category": {"type": "string", "description": "Category (wake_up, personal, work, academic, health_habits, appointments, deadlines, finance, travel_commute, conditional, emergency)."},
                    "priority": {"type": "string", "enum": ["low", "normal", "high", "urgent", "critical"]},
                    "reminder_type": {"type": "string", "enum": ["one_time", "recurring", "offset", "conditional", "wake_up"]},
                    "rrule": {"type": "string", "description": "Recurrence rule (daily, weekdays, weekend, weekly:mon,thu, biweekly, monthly:15, or RFC-5545 RRULE)."},
                    "channels": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["telegram", "desktop", "web", "phone_call"]},
                        "description": "Delivery channels.",
                    },
                    "escalation_policy": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "Ordered escalation steps: [{delay_min, channel, require_ack, ring_duration_sec?}].",
                    },
                    "allow_phone_call": {"type": "boolean", "description": "Set true ONLY when user explicitly asks to ring/call their phone."},
                    "ack_required": {"type": "boolean", "description": "Whether escalation continues until acknowledged."},
                    "snooze_minutes": {"type": "integer", "description": "Minutes to snooze when action='snooze'."},
                    "scope": {"type": "string", "enum": ["series", "future", "single"], "description": "Cancellation scope for recurring reminders."},
                    "recurrence_action": {"type": "string", "enum": ["pause", "resume", "skip_next", "modify_future"]},
                    "view": {"type": "string", "enum": ["all", "upcoming", "due", "overdue", "snoozed", "recurring", "completed", "failed", "history"]},
                    "task_id": {"type": "string", "description": "Optional linked PocketDock task ID."},
                    "event_id": {"type": "string", "description": "Optional linked Calendar event ID."},
                    "expected_revision": {"type": "integer", "description": "Optional optimistic concurrency revision for updates."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_pocketdock_tasks",
            "description": (
                "Manage Bleu's canonical PocketDock todos and reminders across Notch, Desktop Chat, Voice, and AOI Web. "
                "Supports full lifecycle: list, add, update, reschedule, complete, reopen, delete, snooze, search, summarize, upcoming, overdue, and parse_nl (natural Indonesian/English/code-switched task & temporal extraction). "
                "For reminders or scheduled tasks, supply due_at/reminder_at as ISO 8601 with Asia/Jakarta (+07:00) offset, or pass natural_text with action='parse_nl'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list",
                            "add",
                            "update",
                            "reschedule",
                            "complete",
                            "reopen",
                            "delete",
                            "snooze",
                            "search",
                            "summarize",
                            "upcoming",
                            "overdue",
                            "parse_nl",
                        ],
                    },
                    "task_id": {"type": "string", "description": "Optional canonical task ID for update/reschedule/complete/snooze/delete."},
                    "title": {"type": "string", "description": "Task title or search phrase."},
                    "natural_text": {"type": "string", "description": "Raw natural-language Indonesian/English sentence for action='parse_nl'."},
                    "priority": {"type": "integer", "description": "1 (low), 2 (normal), 3 (high/urgent)."},
                    "category": {"type": "string", "description": "Optional category (academic, work, finance, infra, shopping, personal, general)."},
                    "due_at": {"type": "string", "description": "Optional ISO 8601 due date-time with offset (e.g. 2026-12-17T08:00:00+07:00)."},
                    "reminder_at": {"type": "string", "description": "Optional separate ISO 8601 reminder trigger time (e.g. 1 hour before due_at)."},
                    "recurrence": {"type": "string", "description": "Optional recurrence (daily, weekdays, weekend, weekly:monday, biweekly, monthly:15)."},
                    "notes": {"type": "string", "description": "Optional notes or context."},
                    "snooze_minutes": {"type": "integer", "description": "Minutes to snooze when action='snooze' (default 15)."},
                    "conversation_id": {"type": "string", "description": "Optional thread ID for conversational follow-up references ('yang tadi')."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_personal_os",
            "description": (
                "Unified Personal Operating System Full-CRUD & Intelligence tool across Tasks, Reminders, Notes, "
                "Projects, Calendar Events, Capture Inbox, Focus Sessions, Routines, Duplicate Merge, Bulk Archive, "
                "Task Breakdown, Schedule Conflicts, and Personal Daily Briefing. "
                "Destructive/bulk operations return requires_confirmation=true unless confirmed=true."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "entity": {
                        "type": "string",
                        "enum": ["task", "todo", "reminder", "note", "project", "calendar", "inbox", "focus", "routine", "briefing", "nl"],
                    },
                    "action": {
                        "type": "string",
                        "description": "CRUD/lifecycle action: create, list, update, delete, archive, restore, merge, find_duplicates, bulk_archive_completed, breakdown, capture, convert_to_todo, conflicts, start, pause, resume, complete, execute_nl.",
                    },
                    "entity_id": {"type": "string", "description": "Optional canonical entity ID."},
                    "data": {"type": "object", "description": "Structured payload fields (title, content, start_at, duration_min, text, etc.)."},
                    "confirmation_token": {"type": "string", "description": "Bound single-use confirmation token returned by a prior preview for moderate/high-risk mutations."},
                    "confirmed": {"type": "boolean", "description": "Legacy flag; destructive/bulk mutations require confirmation_token."},
                },
                "required": ["entity", "action"],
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
                "Open a public webpage in a real headless Chromium browser with optional interactive actions "
                "(click, fill, type, press, select_option, scroll, scroll_end, wait_for_selector, wait_for_text, expand, switch_tab), "
                "CSS selector extraction, HTML table/JSON-LD/Markdown extraction, bounded XHR/Fetch JSON capture, "
                "accessibility element inspection, validated document downloads, and viewport/full-page/element screenshots. "
                "Use lightweight tools for RSS feeds, JSON/APIs and direct PDFs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https URL to open"},
                    "actions": {
                        "type": "array",
                        "description": "Optional bounded interactive actions (max 12): [{type, selector/target, value/text, dy, steps, tab_index}]",
                        "items": {"type": "object"},
                    },
                    "selectors": {
                        "type": "array",
                        "description": "Optional CSS selectors to extract matching element texts from the live DOM",
                        "items": {"type": "string"},
                    },
                    "capture_json": {"type": "boolean", "description": "Capture bounded non-tracker XHR/Fetch JSON responses"},
                    "network_url_filter": {"type": "string", "description": "Optional URL substring filter for captured JSON responses"},
                    "include_a11y": {"type": "boolean", "description": "Return interactive accessibility/control elements summary"},
                    "allow_downloads": {"type": "boolean", "description": "Allow and extract validated document downloads (PDF/DOCX/XLSX/CSV/TXT)"},
                    "screenshot": {"type": "boolean", "description": "Capture a PNG screenshot"},
                    "full_page": {"type": "boolean", "description": "Capture bounded full-page screenshot when screenshot=true"},
                    "screenshot_selector": {"type": "string", "description": "Optional selector for element screenshot when screenshot=true"},
                    "prefer_static": {"type": "boolean", "description": "Prefer lightweight HTTP fetch if no rendering is required"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "crawl_website",
            "description": (
                "Crawl bounded same-domain (or explicitly allowed) pages starting from a public seed URL, "
                "respecting robots.txt, URL normalization, canonical deduplication, optional sitemap discovery, "
                "CSS selectors, and incremental content-fingerprint change detection. Set background=true for longer crawls."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https seed URL"},
                    "max_pages": {"type": "integer", "description": "Max pages to crawl (1-8 for JS, 1-20 for HTTP)"},
                    "max_depth": {"type": "integer", "description": "Max link depth (1-3)"},
                    "render_js": {"type": "boolean", "description": "Use headless Chromium across crawled pages (default false)"},
                    "discover_sitemap": {"type": "boolean", "description": "Seed crawl queue from /sitemap.xml if present"},
                    "allowed_domains": {"type": "array", "items": {"type": "string"}, "description": "Additional allowed domains"},
                    "selectors": {"type": "array", "items": {"type": "string"}, "description": "Optional CSS selectors (when render_js=true)"},
                    "background": {"type": "boolean", "description": "Run asynchronously and return job_id immediately"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_crawl_status",
            "description": (
                "Check status/progress of a crawl job by job_id, optionally resume a paused job, or export results "
                "as json, markdown, or csv."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Crawl job ID returned by crawl_website"},
                    "resume": {"type": "boolean", "description": "Resume a paused crawl job"},
                    "export_format": {"type": "string", "enum": ["", "json", "markdown", "csv"], "description": "Optional export format"},
                },
                "required": ["job_id"],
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
        {
            "type": "function",
            "function": {
                "name": "list_openclaw_capabilities",
                "description": (
                    "List live OpenClaw Gateway plugins, directly callable plugin tools (e.g. workboard, wiki, marketplace plugins), "
                    "workspace SKILL.md skills, and the AOI vs OpenClaw capability ownership matrix."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "refresh": {
                            "type": "boolean",
                            "description": "Set true to refresh the live OpenClaw catalog after plugin changes.",
                        }
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "read_openclaw_skill",
                "description": (
                    "Read a specific OpenClaw workspace SKILL.md instruction guide on demand by slug "
                    "(e.g. 'deep-research', 'beszel', 'undira-copilot', 'commute')."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "slug": {
                            "type": "string",
                            "description": "Skill folder slug under workspace/skills/",
                        }
                    },
                    "required": ["slug"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "delegate_openclaw_agent",
                "description": (
                    "Bounded OpenClaw agent delegation. Use ONLY when a capability genuinely requires OpenClaw's "
                    "agent runtime, non-tool hooks, or multi-step skill execution rather than a direct tool call."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "task": {
                            "type": "string",
                            "description": "Concise bounded sub-task for OpenClaw agent execution.",
                        },
                        "skill_hint": {
                            "type": "string",
                            "description": "Optional OpenClaw skill or plugin hint.",
                        },
                    },
                    "required": ["task"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_ai_leaderboard",
                "description": (
                    "Query verified AI model and agent performance leaderboards (LiveBench for standalone models, "
                    "SWE-bench Verified/Multimodal and Aider Polyglot for coding agents, plus live OpenRouter pricing "
                    "and value-for-money index). Always separates standalone models from agent systems."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "entity_type": {"type": "string", "enum": ["model", "agent"], "description": "Rank standalone models or full agent systems"},
                        "benchmark_id": {"type": "string", "description": "livebench_global, livebench_reasoning, livebench_coding, swebench_verified, swebench_multimodal, aider_polyglot"},
                        "view": {"type": "string", "enum": ["", "open_weight", "budget", "best_value"]},
                        "query": {"type": "string", "description": "Optional model/provider filter"},
                        "limit": {"type": "integer", "description": "Max entries (default 10)"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "discover_google_drive",
                "description": (
                    "Read-only live Drive discovery. For broad requests inspect root and recent files. "
                    "For searches, use a concise document/project name and optionally a few relevant names "
                    "from the user's context. Without account_key, inspect both authorized accounts separately. "
                    "Sampled root and recent results provide context, not proof of a match."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Short title or project name; omit to explore"},
                        "alternatives": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
                        "account_key": {"type": "string", "enum": ["personal_drive", "college_workspace"]},
                        "view": {"type": "string", "enum": ["root", "recent", "shared"]},
                        "mime_filter": {"type": "string", "enum": ["folders", "docs", "pdf", "sheets", "slides", "images", "media"]},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "search_google_drive_knowledge",
                "description": (
                    "Search Bleu's selectively indexed private Google Drive documents with strict per-account namespace "
                    "isolation (personal_drive vs college_workspace). Returns minimal untrusted excerpts with original document URLs."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search keywords"},
                        "account_key": {"type": "string", "enum": ["personal_drive", "college_workspace"], "description": "Optional explicit account namespace"},
                        "limit": {"type": "integer", "description": "Max excerpts (default 6)"},
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_college_workspace_updates",
                "description": (
                    "Read-only summary of College Workspace Gmail messages, upcoming Calendar events with Google Meet links, "
                    "and Google Classroom coursework deadlines when the college account is connected."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "gmail_query": {"type": "string", "description": "Optional Gmail filter query (default newer_than:14d)"},
                        "days_ahead": {"type": "integer", "description": "Calendar lookahead days (default 14)"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "google_workspace_status",
                "description": (
                    "Inspect connected Google accounts (college_workspace vs personal_drive), token health, "
                    "authorized services (Drive, Docs, Gmail, Calendar, write permissions), and live storage quota."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "refresh_quota": {"type": "boolean", "description": "Refresh live storage quota from Drive API"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "google_drive_action",
                "description": (
                    "Interact with Bleu's authorized Google Drive & Google Docs: list/search/recent/shared files, "
                    "read structured Google Docs or preview PDFs/DOCX, check 5 TB storage quota, create folders, "
                    "rename/move files, create native Google Docs, or upload a Friday-generated artifact to Drive. "
                    "Write actions require explicit drive.file permission and never silently overwrite existing files."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "list",
                                "search",
                                "recent",
                                "shared",
                                "preview",
                                "read_doc",
                                "storage_quota",
                                "create_folder",
                                "rename",
                                "move",
                                "create_doc",
                                "upload_artifact",
                            ],
                        },
                        "account_key": {"type": "string", "enum": ["personal_drive", "college_workspace"]},
                        "query": {"type": "string", "description": "File name search query or folder hint"},
                        "folder_id": {"type": "string", "description": "Folder ID (default root)"},
                        "file_id": {"type": "string", "description": "Drive file or Google Doc ID"},
                        "name": {"type": "string", "description": "New folder/file/doc title or upload filename"},
                        "content": {"type": "string", "description": "Text content for create_doc"},
                        "artifact_id": {"type": "string", "description": "AOI artifact ID for upload_artifact"},
                        "mime_filter": {"type": "string", "enum": ["folders", "docs", "pdf", "sheets", "slides"]},
                        "overwrite": {"type": "boolean", "description": "Explicitly overwrite existing file (default false)"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "google_gmail_search",
                "description": (
                    "Search authorized Gmail accounts independently or read one specific message (strictly read-only). "
                    "Use for course announcements, lecturer emails, deadlines, and Google Meet links."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["search", "read"], "description": "Default search"},
                        "query": {"type": "string", "description": "Gmail search query (default newer_than:14d)"},
                        "message_id": {"type": "string", "description": "Gmail message ID when action=read"},
                        "account_key": {"type": "string", "enum": ["personal_drive", "college_workspace"], "description": "Source account required for reading a message by ID."},
                        "limit": {"type": "integer", "description": "Max messages (default 8)"},
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "google_calendar_manage",
                "description": (
                    "Sync selected Google Calendars or (when explicit calendar.events write scope is granted) "
                    "create, update, or delete an event on Google Calendar. Uses Asia/Jakarta by default."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["sync", "create", "update", "delete"]},
                        "account_key": {"type": "string", "enum": ["college_workspace", "personal_drive"]},
                        "calendar_id": {"type": "string", "description": "Calendar ID (default primary)"},
                        "event_id": {"type": "string", "description": "Event ID for update/delete"},
                        "summary": {"type": "string", "description": "Event title"},
                        "start_iso": {"type": "string", "description": "ISO start timestamp"},
                        "end_iso": {"type": "string", "description": "ISO end timestamp"},
                        "description": {"type": "string", "description": "Optional description"},
                        "all_day": {"type": "boolean"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_aoi_capabilities",
                "description": (
                    "Inspect AOI's authoritative unified capability registry, architectural intent (why each feature exists), "
                    "Native AOI vs. OpenClaw plugin reconciliation (identifying redundant/intentionally disabled plugins), "
                    "VPS vs. opportunistic Compute Mesh execution readiness, and Watchtower/skill telemetry. "
                    "Use this whenever asked what Friday can actually do, which capabilities are working, why a feature exists, "
                    "worker/mesh readiness, or system limitations."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "section": {
                            "type": "string",
                            "enum": ["all", "capabilities", "reconciliation", "execution_readiness", "watchlist_audit", "skill_telemetry"],
                            "description": "Optional section filter to keep output compact (default 'all').",
                        },
                        "capability_id": {
                            "type": "string",
                            "description": "Optional specific capability ID (e.g. 'compute_mesh', 'kulon_campus_sync', 'web_intelligence', 'resource_coordinator').",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "manage_vault",
                "description": (
                    "Securely store, organize, update, search, or (only on explicit owner request) retrieve credentials in AOI's "
                    "encrypted Credentials Vault (VPS IPs/SSH, API keys, web logins, emails, cloud accounts, databases). "
                    "Use action='store' when Bleu pastes credentials and asks to save/organize them (auto-upserts by title, "
                    "encrypts at rest, archives prior secret version, and never echoes raw secrets in logs). "
                    "Use action='list'/'search'/'status' for zero-leak metadata lookup. "
                    "Use action='reveal' ONLY when Bleu explicitly asks to retrieve a specific password/token/key in this message."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["status", "list", "search", "get_metadata", "store", "update", "reveal"],
                        },
                        "item_id": {"type": "string"},
                        "query": {"type": "string", "description": "Search query for list/search"},
                        "title": {"type": "string", "description": "Clean human-readable title (e.g. 'Oracle Cloud Batam VPS')"},
                        "category": {
                            "type": "string",
                            "enum": ["vps_server", "email", "api_key", "cloud_account", "database", "web_login", "ssh_key", "domain_dns", "finance_billing", "software_license", "wifi_network", "other"],
                        },
                        "provider": {"type": "string"},
                        "environment": {"type": "string", "enum": ["prod", "staging", "dev", "personal", "work"]},
                        "username": {"type": "string"},
                        "email": {"type": "string"},
                        "host": {"type": "string"},
                        "private_ip": {"type": "string"},
                        "tailscale_ip": {"type": "string"},
                        "port": {"type": "string"},
                        "url": {"type": "string"},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "notes": {"type": "string"},
                        "pinned": {"type": "boolean"},
                        "expires_at": {"type": "string"},
                        "rotate_every_days": {"type": "integer"},
                        "secrets": {
                            "type": "object",
                            "properties": {
                                "password": {"type": "string"},
                                "api_key": {"type": "string"},
                                "token": {"type": "string"},
                                "private_key": {"type": "string"},
                                "recovery_codes": {"type": "string"},
                                "totp_secret": {"type": "string"},
                                "connection_string": {"type": "string"},
                                "secret_notes": {"type": "string"},
                            },
                        },
                        "confirm_owner_reveal": {
                            "type": "boolean",
                            "description": "Must be true ONLY when Bleu explicitly asked to retrieve this secret in the current message.",
                        },
                        "limit": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "manage_beam",
                "description": (
                    "Interact with AOI Beam (2-way AirDrop between AOI and Telegram). "
                    "Use action='beam_chat_attachment' when Bleu uploads file(s) in chat and asks to put them into Beam or send to Telegram. "
                    "Use action='store_snippet' to save text/code/HTML/prompts into Beam (and optionally push to Telegram). "
                    "Use action='list'/'search'/'get_item' to inspect or read items/snippets from Beam. "
                    "Use action='send_to_telegram' to push an existing Beam item to Telegram. "
                    "Use action='sync_telegram' to pull new files sent from Telegram into Beam. "
                    "Use action='create_share_link' to generate a signed download URL."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": ["status", "list", "search", "get_item", "store_snippet", "beam_chat_attachment", "send_to_telegram", "sync_telegram", "create_share_link"],
                        },
                        "item_id": {"type": "string"},
                        "query": {"type": "string"},
                        "direction": {"type": "string", "enum": ["all", "aoi_to_telegram", "telegram_to_aoi", "local_drop"]},
                        "title": {"type": "string"},
                        "text": {"type": "string", "description": "Snippet/code/prompt/HTML text for store_snippet"},
                        "caption": {"type": "string"},
                        "content_kind": {"type": "string", "enum": ["auto", "code", "html", "markdown", "prompt", "json", "link", "text"]},
                        "language": {"type": "string"},
                        "send_to_telegram": {"type": "boolean"},
                        "attachment_name": {"type": "string"},
                        "attachment_index": {"type": "integer"},
                        "hours": {"type": "integer"},
                        "max_downloads": {"type": "integer"},
                        "ttl_hours": {"type": "integer"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "manage_aoi_control_and_hub",
                "description": (
                    "Monitor & control AOI's Token Usage, Core Features Scheduler (active-hours WIB, daily token cap, real Pause/Resume, Freeze All), "
                    "and Automation Hub (Multi-VPS Beszel Fleet Radar, Vault Renewal Radar, UNDIRA Kulon 24/7 Batam status, and Web Watchers)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "token_overview",
                                "list_features",
                                "pause_feature",
                                "resume_feature",
                                "update_schedule",
                                "freeze_all_background",
                                "resume_all_background",
                                "fleet_radar",
                                "renewals_radar",
                                "kulon_status",
                                "watchers_list",
                                "watcher_add",
                                "watcher_check",
                            ],
                        },
                        "feature_id": {"type": "string", "description": "Feature ID (e.g. intel_crawler, personal_os_cycle, web_browser, kulon_autopilot, beam_telegram_sync, learning_dream, vector_sync, web_watchers)"},
                        "days": {"type": "integer"},
                        "reason": {"type": "string"},
                        "schedule_enabled": {"type": "boolean"},
                        "active_start_wib": {"type": "string", "description": "HH:MM WIB"},
                        "active_end_wib": {"type": "string", "description": "HH:MM WIB"},
                        "days_of_week": {"type": "array", "items": {"type": "string"}},
                        "interval_minutes": {"type": "integer"},
                        "daily_token_cap": {"type": "integer"},
                        "probe_live": {"type": "boolean"},
                        "label": {"type": "string"},
                        "url": {"type": "string"},
                        "selector_keyword": {"type": "string"},
                        "watcher_id": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "inspect_system_awareness",
                "description": (
                    "Read-only operational self-inspection of AOI & Friday's verified persistent Self-Model: "
                    "identity & architecture, live hosting environment & hardware resources (CPU/RAM/Swap/Disk/OS/services), "
                    "installed software & dependencies, explicit 10-state capability registry (installed/configured/authorized/enabled/healthy/degraded/unavailable), "
                    "chronological deployment & feature changelog, architecture component relationships, known limitations, and awareness health. "
                    "Use whenever asked where Friday runs, what changed recently, what new capabilities exist, why the system is slow, or how components connect."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "section": {
                            "type": "string",
                            "enum": [
                                "overview",
                                "identity",
                                "infrastructure",
                                "resources",
                                "installed",
                                "capabilities",
                                "changelog",
                                "relationships",
                                "limitations",
                                "health",
                            ],
                            "description": "Which slice of the self-model to inspect (default 'overview').",
                        },
                        "refresh": {
                            "type": "boolean",
                            "description": "Set true to trigger a fresh deterministic reconciliation before reading (default false).",
                        },
                        "change_type": {
                            "type": "string",
                            "description": "Optional changelog filter (e.g. new_feature, infrastructure_change, bug_fix).",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Max changelog entries (default 15).",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "hybrid_research",
                "description": (
                    "Run AOI's shared Hybrid Intelligence Orchestrator combining internal AOI state/capabilities/memory "
                    "with external internet research, official documentation, conflict detection, and failure recovery. "
                    "Use when comparing external tools/libraries against AOI's installed capabilities, verifying current "
                    "docs/versions/alternatives, or recovering when an internal tool returns incomplete or failed results."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The question, technical comparison, or topic to research.",
                        },
                        "module": {
                            "type": "string",
                            "enum": [
                                "chat",
                                "research",
                                "documents",
                                "knowledge_memory",
                                "neural_graph",
                                "deck_media",
                                "weather",
                                "devices_system",
                                "capabilities",
                                "council",
                                "tasks_ops",
                            ],
                            "description": "Domain module context (default 'chat').",
                        },
                        "tool_name": {
                            "type": "string",
                            "description": "Optional external tool/library name to compare against AOI's installed capabilities.",
                        },
                        "allow_external": {
                            "type": "boolean",
                            "description": "Allow external web verification when warranted (default true).",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "desktop_action",
                "description": (
                    "Execute a fast, native local action directly on Bleu's paired Windows PC via Friday Desktop "
                    "(zero OpenClaw RPC overhead). Supports launching or focusing installed Windows apps "
                    "(launch_app), listing installed apps (list_apps), listing open windows (list_windows), "
                    "controlling Windows media playback (media_control: play_pause/next/previous), "
                    "logging canonical daily water intake (water_add), or gracefully closing an exact app (close_app). "
                    "Always prefer this over OpenClaw for ordinary Windows app launching, media, and hydration."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "action": {
                            "type": "string",
                            "enum": [
                                "launch_app",
                                "list_apps",
                                "list_windows",
                                "media_control",
                                "water_add",
                                "close_app",
                            ],
                            "description": "Allowlisted native desktop action to execute.",
                        },
                        "query": {
                            "type": "string",
                            "description": "Application name or search query (for launch_app, list_apps, close_app).",
                        },
                        "media_action": {
                            "type": "string",
                            "enum": ["play_pause", "next", "previous"],
                            "description": "Media control verb (for media_control).",
                        },
                        "add_ml": {
                            "type": "integer",
                            "description": "Milliliters of water to add (for water_add, e.g. 250).",
                        },
                    },
                    "required": ["action"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_desktop_activity",
                "description": (
                    "Retrieve Bleu's measured Windows PC application usage, gaming time, productivity duration, "
                    "daily timeline, and last-opened timestamps from AOI's structured desktop activity store. "
                    "Use this whenever Bleu asks what they did today/yesterday/this week/month, how long they "
                    "played a game or coded, or when they last opened an app. Always report only measured records; "
                    "never invent missing activity."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "range": {
                            "type": "string",
                            "enum": ["day", "week", "month"],
                            "description": "Aggregation period (default 'day').",
                        },
                        "date": {
                            "type": "string",
                            "description": "Optional YYYY-MM-DD local anchor date (defaults to today in Asia/Jakarta).",
                        },
                        "app_query": {
                            "type": "string",
                            "description": "Optional app display name or exe filter (e.g. 'VALORANT', 'Visual Studio Code').",
                        },
                        "category": {
                            "type": "string",
                            "description": "Optional category filter (gaming, development, writing, research, creative, communication, media).",
                        },
                        "include_timeline": {
                            "type": "boolean",
                            "description": "Include session-by-session local timeline rows.",
                        },
                        "last_opened": {
                            "type": "boolean",
                            "description": "Set true to query when app_query was last opened instead of a duration summary.",
                        },
                        "project_name": {
                            "type": "string",
                            "description": "Optional confirmed project name to retrieve linked sessions and last known activity.",
                        },
                        "include_journal": {
                            "type": "boolean",
                            "description": "Include daily digital journal annotations and notable transitions.",
                        },
                        "include_workflows": {
                            "type": "boolean",
                            "description": "Include confirmed recurring workflows.",
                        },
                    },
                },
            },
        },
    ]
)


