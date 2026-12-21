"""Adaptive Editorial Response Classifier & Real-Data Block Builders (`adaptive_response.py`).

Pure deterministic domain module (never imports `friday_api` or `api.*`, zero LLM calls).
Maps user intent + actual AOI tool outputs into typed, allowlisted `aoi-block`
editorial layouts matching Friday's Memphis + Editorial design system.

Honesty invariants:
  - Simple conversational questions stay plain prose (`should_render_rich: False`).
  - Never fabricates headlines, images, product benchmarks, transactions, ETA,
    system metrics, or source citations.
  - Returns `None` from builders whenever verified structured evidence is missing,
    so Friday gracefully falls back to readable prose.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))

RICH_BLOCK_TYPES = frozenset(
    {
        "editorial_weather",
        "news_editorial",
        "tech_comparison",
        "system_health_brief",
        "project_brief",
        "academic_lesson",
        "finance_brief",
        "travel_itinerary",
        "diagnostic_report",
        "daily_briefing",
    }
)

_INDONESIAN_RE = re.compile(
    r"\b(?:gimana|bagaimana|hari ini|sekarang|tolong|coba|cek|lihat|berita|kabar|"
    r"bandingin|bandingkan|lebih bagus|harga|pengeluaran|gaji|tagihan|liburan|itinerary|"
    r"kenapa|error|rusak|jadwal|kuliah|kelas|tugas|projek|proyek|progress|progres|"
    r"belajar|jelasin|jelaskan|ringkas|cuaca|hujan|pulang|berangkat|gw|gue|lu|kamu|saya)\b",
    re.IGNORECASE,
)

_SIMPLE_CASUAL_RE = re.compile(
    r"^\s*(?:hi|hey|halo|hai|hello|pagi|siang|sore|malam|yo|ok|oke|sip|siap|"
    r"thanks|makasih|terima kasih|thank you|mantap|noted|yes|no|ya|gak|nggak|enggak|"
    r"apa kabar|who are you|siapa kamu|siapa lu|test|testing|ping)\b[!.?\s]*$",
    re.IGNORECASE,
)

_CATEGORY_RULES: tuple[tuple[str, str, str, re.Pattern[str]], ...] = (
    (
        "weather",
        "editorial_weather",
        "time_sensitive",
        re.compile(
            r"\b(?:cuaca|weather|forecast|prakiraan|bmkg|hujan|rain|gerimis|suhu|temperature|"
            r"kelembapan|humidity|angin|wind|peringatan cuaca|commute weather)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "daily_briefing",
        "daily_briefing",
        "time_sensitive",
        re.compile(
            r"\b(?:morning brief|daily brief|today'?s brief|briefing hari ini|ringkasan hari ini|"
            r"agenda hari ini|apa jadwal hari ini|today overview|daily overview|recap hari ini|"
            r"rencana hari ini|what'?s on my plate)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "system_health",
        "system_health_brief",
        "data_rich",
        re.compile(
            r"\b(?:status vps|status server|server health|system health|device health|"
            r"kondisi sistem|kondisi perangkat|semua device|all devices|ram usage|cpu usage|"
            r"disk usage|uptime|tailscale status|infrastructure|infrastruktur|beszel|glances|"
            r"friday doctor|monitoring|latency)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "news",
        "news_editorial",
        "time_sensitive",
        re.compile(
            r"\b(?:berita|news|headline|headlines|kabar terbaru|current events|breaking|"
            r"berita hari ini|tech news|ai news|news roundup|news digest|update terbaru)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "tech_comparison",
        "tech_comparison",
        "comparison",
        re.compile(
            r"\b(?:bandingin|bandingkan|compare|comparison|versus|\bvs\.?\b|mana yang lebih bagus|"
            r"which is better|benchmark|benchmarks|gpu|cpu|laptop|monitor|oled|qd-oled|ips|"
            r"iem|headphone|dac|iphone|android|smartphone|specs?|spesifikasi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "project_progress",
        "project_brief",
        "action_oriented",
        re.compile(
            r"\b(?:progress|progres|milestone|roadmap|sprint|blocker|blockers|release notes|"
            r"deployment status|deploy status|status proyek|status project|project update|"
            r"update proyek|kanban|pending work|testing status)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "finance",
        "finance_brief",
        "data_rich",
        re.compile(
            r"\b(?:keuangan|finance|expense|expenses|pengeluaran|pemasukan|income|cash flow|"
            r"cashflow|budget|anggaran|tagihan|recurring bill|subscription|langganan|"
            r"spending|transaksi|saldo|uang)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "travel",
        "travel_itinerary",
        "interactive",
        re.compile(
            r"\b(?:itinerary|rencana perjalanan|trip plan|travel plan|liburan|vacation|"
            r"wisata|route plan|trip to|liburan ke|jalan-jalan ke|perjalanan ke|"
            r"\d+\s*(?:hari|day|days)\s*(?:di|in|ke|to))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "troubleshooting",
        "diagnostic_report",
        "action_oriented",
        re.compile(
            r"\b(?:troubleshoot|troubleshooting|diagnos(?:e|is|tic|tics)|debug|root cause|"
            r"penyebab|error|crash|crashed|exception|traceback|tidak bisa|nggak bisa|gak bisa|"
            r"gagal|broken|failing|kenapa lemot|lemot|overheat|hang|freeze|kenapa mati|502|500|404|401|timeout|oom)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "academic",
        "academic_lesson",
        "explained",
        re.compile(
            r"\b(?:flashcard|flashcards|quiz|kuis|latihan soal|practice question|study guide|"
            r"materi kuliah|rangkum materi|konsep|lesson|teach me|ajari|pelajari|"
            r"explain how|jelasin cara|jelaskan cara|jelasin konsep|jelaskan konsep|"
            r"apa bedanya|difference between|algoritma|teorema|rumus|kulon)\b",
            re.IGNORECASE,
        ),
    ),
)

_COMPARISON_SIGNAL_RE = re.compile(
    r"\b(?:bandingin|bandingkan|compare|versus|\bvs\.?\b|mana yang lebih|which is better|difference between|apa bedanya)\b",
    re.IGNORECASE,
)

_STRONG_TECH_NOUN_RE = re.compile(
    r"\b(?:gpu|cpu|laptop|monitor|oled|qd-oled|ips|iem|headphone|dac|iphone|android|smartphone|rtx|ryzen|intel|m3|m4|benchmark|spec|spesifikasi)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT_ADAPTIVE_GUIDANCE = (
    "ADAPTIVE EDITORIAL UI (`aoi-block`): Select the most fitting presentation for the user's intent — "
    "NEVER force short casual chat, simple yes/no questions, or greetings into a card or dashboard. "
    "When a structured visual layout genuinely improves clarity, emit ONE compact ```aoi-block JSON fence "
    "using an allowlisted type with real verified facts only (zero fabricated metrics, images, benchmarks, "
    "transactions, URLs, or ETA): "
    "`news_editorial` (digital newsroom: headline, summary, heroStory{title,source,date,url,summary,whyItMatters,evidenceKind,imageUrl?}, stories[], timeline[]?, sources[]?), "
    "`tech_comparison` (side-by-side review: title, products[{name,tagline?,price?,badge?,specs?,pros[],cons[],bestFor?}], benchmarks[{metric,unit?,sourceKind:'spec'|'benchmark'|'estimate',values:{[product]:number}}]?, specRows[{label,values[]}]?, verdict?, sources[]?), "
    "`system_health_brief` (ops monitor: headline, overallStatus:'healthy'|'degraded'|'offline'|'unknown', lastChecked, metrics[{label,value,detail?,status?}], nodes[{name,role?,status,latencyMs?,cpuPct?,memPct?,diskPct?,note?}], incidents[]?, recommendations[]?), "
    "`project_brief` (progress report: title, status, summary?, completionPct?, milestones[{title,date?,status:'done'|'in_progress'|'pending'|'blocked',detail?}], tasks[{title,status:'completed'|'in_progress'|'planned'|'blocked',tag?,note?}], testingStatus?, deployStatus?, nextActions[]?), "
    "`academic_lesson` (lesson/flashcards/quiz: title, subject?, concept, summary, sections[{heading,body,example?}], flashcards[{front,back}]?, quiz[{question,options[],answerIndex,explanation}]?, references[]?), "
    "`finance_brief` (finance: title, period?, dataOrigin:'connected'|'user_provided', currency, summaryMetrics[{label,value,tone?}], categories[{label,amount,pct?}], cashflow[]?, bills[{name,due?,amount,status?}]?, observations[]?), "
    "`travel_itinerary` (trip planner: title, destination, duration?, routeStops[{name,note?,weather?}], days[{day,title,items[{time?,title,detail?,cost?}]}], budgetNote?, trafficNote?), "
    "`diagnostic_report` (troubleshooting: title, symptom, severity:'low'|'medium'|'high'|'critical', evidence[], causes[{title,confidence:'confirmed'|'likely'|'hypothesis',basis,detail?}], steps[{title,risk:'low'|'medium'|'high',detail}], checklist[{label,done?}]?), "
    "`daily_briefing` (Today bento: headline, dateLabel?, weatherSummary?, agenda[{time?,title,source?,priority?}], reminders[{title,due?,priority?}], projects[]?, nextActions[]?), "
    "or legacy `editorial_weather`, `editorial_spread`, `news_digest`, `curated_cards`, `code_diff`, `key_takeaways`, `editorial_summary`, `key_findings`, `timeline`, `comparison`, `checklist`, `scenario_calculator`."
)


def _detect_lang(text: str) -> str:
    return "id" if _INDONESIAN_RE.search(text or "") else "en"


def _safe_str(value: Any, limit: int = 240) -> str:
    return re.sub(r"[\x00-\x1f<>`]", " ", str(value or "")).strip()[:limit]


def _safe_url(value: Any) -> str | None:
    raw = str(value or "").strip()
    return raw if re.match(r"^https?://[^\s\"'<>]+$", raw, re.IGNORECASE) else None


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float("inf"), float("-inf")):
        return None
    return num


def classify_response_intent(
    user_message: str,
    *,
    tools_invoked: list[str] | None = None,
) -> dict[str, Any]:
    """Classify user message into one of 11 editorial categories & complexity tiers.

    Simple greetings and short general questions strictly stay `plain_prose`
    so Friday never turns casual conversation into a dashboard.
    """
    raw = " ".join(str(user_message or "").strip().split())
    lang = _detect_lang(raw)
    tools = set(tools_invoked or [])

    if not raw or _SIMPLE_CASUAL_RE.match(raw):
        return {
            "category": "general",
            "preferred_block": "plain_prose",
            "complexity": "simple",
            "should_render_rich": False,
            "language": lang,
            "reason": "casual_or_greeting",
        }

    # Short conceptual definitions stay simple conversational prose unless asking for a lesson/quiz
    if re.match(
        r"^(?:what is|what does|define|apa itu|apa arti|arti|siapa)\b",
        raw,
        re.IGNORECASE,
    ) and len(raw.split()) <= 7 and not re.search(r"\b(?:quiz|kuis|flashcard|vs|bandingin|diagram|lesson)\b", raw, re.I):
        return {
            "category": "general",
            "preferred_block": "plain_prose",
            "complexity": "simple",
            "should_render_rich": False,
            "language": lang,
            "reason": "short_definition",
        }

    # Tool-informed priority boosts
    if "check_commute_weather" in tools and not (tools - {"check_commute_weather"}):
        return {
            "category": "weather",
            "preferred_block": "editorial_weather",
            "complexity": "time_sensitive",
            "should_render_rich": True,
            "language": lang,
            "reason": "weather_tool",
        }
    if "check_all_devices_health" in tools and not (tools - {"check_all_devices_health", "run_friday_doctor"}):
        return {
            "category": "system_health",
            "preferred_block": "system_health_brief",
            "complexity": "data_rich",
            "should_render_rich": True,
            "language": lang,
            "reason": "health_tool",
        }

    # Keyword rule matching across all 10 rich categories
    for category, block_type, complexity, pattern in _CATEGORY_RULES:
        if not pattern.search(raw):
            continue
        # Guard: avoid triggering tech_comparison for a single passing mention like "laptop gw lemot"
        if category == "tech_comparison":
            if re.search(r"\b(?:lemot|rusak|error|mati|crash|panas|overheat|hang|freeze)\b", raw, re.I) and not _COMPARISON_SIGNAL_RE.search(raw):
                continue
            if not _COMPARISON_SIGNAL_RE.search(raw) and len(_STRONG_TECH_NOUN_RE.findall(raw)) < 2 and not re.search(r"\bbenchmark\b", raw, re.I):
                continue
        return {
            "category": category,
            "preferred_block": block_type,
            "complexity": complexity,
            "should_render_rich": True,
            "language": lang,
            "reason": f"matched_{category}",
        }

    # Complex multi-sentence explanation fallback stays prose (LLM may still emit editorial_summary/comparison)
    complexity = "explained" if len(raw.split()) >= 14 else "simple"
    return {
        "category": "general",
        "preferred_block": "plain_prose",
        "complexity": complexity,
        "should_render_rich": False,
        "language": lang,
        "reason": "general_conversation",
    }


# ---------------------------------------------------------------------------
# Deterministic Real-Data Builders (zero fabricated values)
# ---------------------------------------------------------------------------


def build_system_health_block(
    probe: dict[str, Any],
    user_message: str = "",
) -> dict[str, Any] | None:
    """Transform real `probe_device_ecosystem()` output into `system_health_brief`.

    Returns `None` when probe has no usable node or host telemetry.
    """
    if not isinstance(probe, dict):
        return None
    lang = _detect_lang(user_message)
    last_checked = _safe_str(probe.get("timestamp") or "", 64) or (
        "Waktu tidak tercatat" if lang == "id" else "Not recorded"
    )
    nodes_out: list[dict[str, Any]] = []

    def _add_node(
        name: str,
        role: str,
        online: bool | None,
        *,
        ip: str | None = None,
        latency_ms: float | None = None,
        cpu_pct: float | None = None,
        mem_pct: float | None = None,
        disk_pct: float | None = None,
        note: str | None = None,
    ) -> None:
        if online is True:
            status = "degraded" if ((cpu_pct or 0) >= 90 or (mem_pct or 0) >= 92 or (disk_pct or 0) >= 92) else "online"
        elif online is False:
            status = "offline"
        else:
            status = "unknown"
        entry: dict[str, Any] = {"name": _safe_str(name, 64), "role": _safe_str(role, 48), "status": status}
        if ip:
            entry["ip"] = _safe_str(ip, 45)
        if latency_ms is not None:
            entry["latencyMs"] = round(latency_ms, 1)
        if cpu_pct is not None:
            entry["cpuPct"] = round(cpu_pct, 1)
        if mem_pct is not None:
            entry["memPct"] = round(mem_pct, 1)
        if disk_pct is not None:
            entry["diskPct"] = round(disk_pct, 1)
        if note:
            entry["note"] = _safe_str(note, 160)
        nodes_out.append(entry)

    laptop = probe.get("laptop_fedora")
    if isinstance(laptop, dict) and laptop:
        mem_pct = _as_float(laptop.get("mem_pct") or laptop.get("memory_pct"))
        cpu_pct = _as_float(laptop.get("cpu_pct"))
        disk_pct = _as_float(laptop.get("disk_pct"))
        _add_node(
            "Fedora Workstation",
            "local-host",
            bool(laptop.get("online", True)),
            ip=laptop.get("ip"),
            cpu_pct=cpu_pct,
            mem_pct=mem_pct,
            disk_pct=disk_pct,
        )

    gw = probe.get("vps_openclaw_gateway")
    if isinstance(gw, dict) and gw:
        gw_health = gw.get("gateway_health")
        gw_note = None
        if isinstance(gw_health, dict) and gw_health.get("error"):
            gw_note = _safe_str(gw_health.get("error"), 120)
        elif gw.get("ssh_error"):
            gw_note = _safe_str(gw.get("ssh_error"), 120)
        _add_node(
            gw.get("name") or "VPS OpenClaw Gateway",
            "gateway",
            bool(gw.get("online")) if "online" in gw else None,
            ip=gw.get("ip"),
            latency_ms=_as_float(gw.get("tcp_18789_rtt_ms")),
            cpu_pct=_as_float(gw.get("cpu_pct")),
            mem_pct=_as_float(gw.get("mem_pct")),
            disk_pct=_as_float(gw.get("disk_pct")),
            note=gw_note,
        )

    mon = probe.get("vps_monitor_beszel")
    if isinstance(mon, dict) and mon:
        note = (
            ("Beszel hub sehat" if lang == "id" else "Beszel hub healthy")
            if mon.get("beszel_hub_healthy")
            else ("Beszel hub belum terkonfirmasi" if lang == "id" else "Beszel hub unverified")
        )
        _add_node(
            mon.get("name") or "VPS Monitor (Beszel)",
            "monitoring",
            bool(mon.get("online")) if "online" in mon else None,
            ip=mon.get("ip"),
            cpu_pct=_as_float(mon.get("cpu_pct")),
            mem_pct=_as_float(mon.get("mem_pct")),
            disk_pct=_as_float(mon.get("disk_pct")),
            note=note,
        )

    phone = probe.get("phone_infinix")
    if isinstance(phone, dict) and phone:
        ping = phone.get("tailscale_ping")
        rtt = _as_float(ping.get("rtt_ms") if isinstance(ping, dict) else None)
        _add_node(
            phone.get("name") or "Infinix Phone",
            "mobile",
            bool(phone.get("online")) if "online" in phone else None,
            ip=phone.get("ip"),
            latency_ms=rtt,
        )

    pc = probe.get("desktop_pc")
    if isinstance(pc, dict) and pc:
        last_seen = pc.get("last_seen")
        _add_node(
            pc.get("name") or "Desktop PC",
            "workstation",
            bool(pc.get("online")) if "online" in pc else None,
            ip=pc.get("ip"),
            note=(f"Terakhir terlihat: {last_seen}" if lang == "id" else f"Last seen: {last_seen}") if last_seen and not pc.get("online") else None,
        )

    # Test-mode / generic node list support
    if not nodes_out and isinstance(probe.get("nodes"), list):
        for item in probe["nodes"][:8]:
            if not isinstance(item, dict):
                continue
            _add_node(
                item.get("name") or "Node",
                item.get("role") or "device",
                bool(item["online"]) if "online" in item else None,
                ip=item.get("ip"),
                latency_ms=_as_float(item.get("latency_ms")),
            )

    if not nodes_out:
        return None

    online_count = sum(1 for n in nodes_out if n["status"] == "online")
    degraded_count = sum(1 for n in nodes_out if n["status"] == "degraded")
    offline_count = sum(1 for n in nodes_out if n["status"] == "offline")
    total_count = len(nodes_out)

    if degraded_count > 0 or (offline_count > 0 and online_count > 0):
        overall = "degraded"
        headline = (
            f"{online_count} dari {total_count} node online — ada yang perlu dicek."
            if lang == "id"
            else f"{online_count} of {total_count} nodes online — attention needed."
        )
    elif online_count == total_count:
        overall = "healthy"
        headline = (
            f"Seluruh {total_count} node aktif & stabil."
            if lang == "id"
            else f"All {total_count} nodes online & healthy."
        )
    elif offline_count == total_count:
        overall = "offline"
        headline = (
            "Semua node yang dicek sedang tidak terjangkau."
            if lang == "id"
            else "All probed nodes appear unreachable."
        )
    else:
        overall = "unknown"
        headline = (
            "Status ekosistem belum dapat dipastikan."
            if lang == "id"
            else "Ecosystem health status is incomplete."
        )

    # Build top hairline metrics ONLY from real available readings
    metrics: list[dict[str, str]] = [
        {
            "label": "Node Online" if lang == "id" else "Nodes Online",
            "value": f"{online_count}/{total_count}",
            "detail": f"{offline_count} offline" if offline_count else ("Semua terjangkau" if lang == "id" else "All reachable"),
            "status": overall,
        }
    ]
    primary_cpu = next((n["cpuPct"] for n in nodes_out if n.get("cpuPct") is not None), None)
    primary_mem = next((n["memPct"] for n in nodes_out if n.get("memPct") is not None), None)
    primary_disk = next((n["diskPct"] for n in nodes_out if n.get("diskPct") is not None), None)
    best_rtt = next((n["latencyMs"] for n in nodes_out if n.get("latencyMs") is not None), None)

    if primary_cpu is not None:
        metrics.append({"label": "CPU", "value": f"{primary_cpu:g}%", "status": "degraded" if primary_cpu >= 90 else "healthy"})
    if primary_mem is not None:
        metrics.append({"label": "RAM", "value": f"{primary_mem:g}%", "status": "degraded" if primary_mem >= 92 else "healthy"})
    if primary_disk is not None:
        metrics.append({"label": "Disk", "value": f"{primary_disk:g}%", "status": "degraded" if primary_disk >= 92 else "healthy"})
    elif best_rtt is not None:
        metrics.append({"label": "RTT", "value": f"{best_rtt:g} ms", "status": "healthy" if best_rtt < 120 else "degraded"})

    incidents = [
        {
            "title": f"{n['name']} ({n['status']})",
            "severity": "high" if n["status"] == "offline" else "medium",
            "detail": n.get("note") or (
                "Node tidak merespons pemeriksaan terakhir."
                if n["status"] == "offline" and lang == "id"
                else "Node did not respond on the latest check."
                if n["status"] == "offline"
                else "Resource utilization elevated."
            ),
        }
        for n in nodes_out
        if n["status"] in {"offline", "degraded"}
    ]

    return {
        "type": "system_health_brief",
        "version": 1,
        "language": lang,
        "eyebrow": "STATUS INFRASTRUKTUR" if lang == "id" else "INFRASTRUCTURE HEALTH",
        "headline": headline,
        "overallStatus": overall,
        "lastChecked": last_checked,
        "dataNote": (
            "Data langsung dari probe ekosistem Tailscale/host AOI."
            if not probe.get("test_mode")
            else "Mode uji lokal — bukan probe jaringan produksi."
        ),
        "metrics": metrics[:4],
        "nodes": nodes_out,
        "incidents": incidents[:5],
        "recommendations": (
            [
                "Cek koneksi Tailscale atau daya pada node yang offline." if lang == "id" else "Check power or Tailscale connectivity on offline nodes."
            ]
            if offline_count
            else []
        ),
        "follow_ups": (
            ["Jalankan Friday Doctor", "Cek pemakaian RAM VPS"] if lang == "id" else ["Run Friday Doctor", "Check VPS memory usage"]
        ),
    }


NEWS_EDITORIAL_PROMPT_DIRECTIVE = (
    "NEWS EDITORIAL FORMAT (ACTIVE FOR THIS TURN): You are composing a Digital Technology Newsroom briefing. "
    "Output ONE compact single-line (no pretty indentation) ```aoi-block JSON fence of type `news_editorial` "
    "using ONLY verified retrieved sources, exact dates, and real https:// URLs from tool results — "
    "NEVER fabricate headlines, images, dates, or full-article claims. "
    "Required shape (do NOT emit a top-level `sources` array — AOI builds the Sources ledger automatically "
    "from heroStory, stories, and extraSources, keeping output compact so JSON never truncates): "
    '{"type":"news_editorial","version":1,"language":"id"|"en","editionLabel":"NEWS / TECHNOLOGY EDITION",'
    '"headline":"...","summary":"...","topics":["AI","Chips"],"accessNote":"...honestly state snippet-only if full articles were not fetched...",'
    '"heroStory":{"title":"...","source":"...","date":"...","url":"https://...","summary":"...","whyItMatters":"...","impact":"...","statusText":"...","evidenceKind":"confirmed"|"analysis"|"allegation"|"speculation","accessLevel":"snippet"|"full_article","imageUrl":"https://..."?,"extraSources":[{"label":"...","url":"https://...","date":"..."}]?},'
    '"stories":[...remaining stories using the same item shape...],'
    '"timeline":[{"when":"...","title":"...","detail":"..."}]?}. '
    "Keep text outside the ```aoi-block fence to 1 short honest disclaimer if snippets only — always close the fence with ``` and do NOT repeat the numbered list in prose."
)


def _domain_label(url: str | None) -> str:
    if not url:
        return ""
    m = re.match(r"^https?://(?:www\.)?([^/:?#]+)", url.strip(), re.IGNORECASE)
    if not m:
        return ""
    return m.group(1)


def extract_news_items_from_tool(tool_name: str, payload: Any) -> list[dict[str, Any]]:
    """Extract normalized article candidates from real AOI search/intel tool payloads."""
    if not isinstance(payload, dict):
        return []
    tool = (tool_name or "").strip().lower()
    raw_rows: list[dict[str, Any]] = []
    default_access = "snippet"

    if tool in {"query_intel_nodes", "list_intel_nodes"}:
        nodes = payload.get("nodes") or payload.get("items") or []
        if isinstance(nodes, list):
            raw_rows.extend(r for r in nodes if isinstance(r, dict))
    elif tool == "list_acquired_articles":
        articles = payload.get("articles") or payload.get("items") or []
        if isinstance(articles, list):
            raw_rows.extend(r for r in articles if isinstance(r, dict))
        default_access = "full_article"
    elif tool == "web_search":
        if payload.get("ok") is True and isinstance(payload.get("results"), list):
            raw_rows.extend(r for r in payload["results"] if isinstance(r, dict))
        else:
            for key in ("news_results", "web_results", "results"):
                vals = payload.get(key)
                if isinstance(vals, list):
                    raw_rows.extend(r for r in vals if isinstance(r, dict))
    elif tool in {"hybrid_research", "research_grounded", "run_deep_research"}:
        for key in ("sources", "results", "articles", "news_results"):
            vals = payload.get(key)
            if isinstance(vals, list):
                raw_rows.extend(r for r in vals if isinstance(r, dict))
    elif tool in {"fetch_webpage", "browse_page"} and payload.get("ok") is True and payload.get("url"):
        raw_rows.append(payload)
        default_access = "full_article"
    else:
        return []

    out: list[dict[str, Any]] = []
    for row in raw_rows:
        title = _safe_str(row.get("title") or row.get("headline") or "", 180)
        url = _safe_url(row.get("url") or row.get("link"))
        if not title and not url:
            continue
        raw_text = str(row.get("content") or row.get("text") or row.get("body") or "")
        text_status = str(row.get("text_status") or "").lower()
        access = (
            "full_article"
            if (default_access == "full_article" or text_status == "stored" or len(raw_text) > 650)
            else "snippet"
        )
        src_field = row.get("source") or row.get("publisher") or row.get("site_name")
        if not src_field and isinstance(row.get("sources"), list) and row["sources"]:
            first_src = row["sources"][0]
            if isinstance(first_src, dict):
                src_field = first_src.get("name") or first_src.get("label")
                url = url or _safe_url(first_src.get("url"))
        source_label = _safe_str(src_field or _domain_label(url) or "Source", 56)
        snippet = _safe_str(
            row.get("summary") or row.get("snippet") or row.get("excerpt") or row.get("description") or "",
            340,
        )
        out.append(
            {
                "title": title or source_label,
                "articleTitle": title or None,
                "summary": snippet,
                "source": source_label,
                "date": _safe_str(
                    row.get("date") or row.get("published_at") or row.get("published") or row.get("created_at") or "",
                    48,
                ) or None,
                "tag": _safe_str(row.get("tag") or row.get("category") or row.get("topic") or "", 32) or None,
                "url": url,
                "imageUrl": _safe_url(row.get("imageUrl") or row.get("image_url") or row.get("thumbnail") or row.get("og_image")),
                "accessLevel": access,
            }
        )
    return out


def build_news_editorial_block(
    items: list[dict[str, Any]],
    *,
    title: str = "",
    user_message: str = "",
    edition_label: str = "",
    access_note: str = "",
    topics: list[str] | None = None,
    timeline: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Build `news_editorial` strictly from real sourced articles/intel nodes (1 to 12 stories)."""
    lang = _detect_lang(user_message)
    cleaned: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for row in items or []:
        if not isinstance(row, dict):
            continue
        headline = _safe_str(row.get("title") or row.get("headline") or "", 180)
        if not headline:
            continue
        dedupe = headline.casefold()
        if dedupe in seen_titles:
            continue
        seen_titles.add(dedupe)
        sources = row.get("sources") if isinstance(row.get("sources"), list) else []
        first_src = sources[0] if sources and isinstance(sources[0], dict) else {}
        url = _safe_url(row.get("url") or first_src.get("url"))
        src_name = _safe_str(
            row.get("source")
            or first_src.get("name")
            or first_src.get("label")
            or _domain_label(url)
            or "Source",
            56,
        )
        image_url = _safe_url(row.get("imageUrl") or row.get("image_url") or row.get("thumbnail"))
        access_level = "full_article" if row.get("accessLevel") == "full_article" else "snippet"
        ev_kind = row.get("evidenceKind")
        story: dict[str, Any] = {
            "title": headline,
            "summary": _safe_str(row.get("summary") or row.get("snippet") or row.get("excerpt") or "", 360),
            "source": src_name,
            "date": _safe_str(row.get("date") or row.get("published_at") or row.get("created_at") or "", 48) or None,
            "tag": _safe_str(row.get("tag") or row.get("category") or "", 32) or None,
            "url": url,
            "imageUrl": image_url,
            "articleTitle": _safe_str(row.get("articleTitle") or headline, 180) or None,
            "accessLevel": access_level,
            "evidenceKind": (
                ev_kind
                if ev_kind in {"confirmed", "analysis", "allegation", "speculation"}
                else "confirmed"
            ),
        }
        if row.get("whyItMatters"):
            story["whyItMatters"] = _safe_str(row["whyItMatters"], 360)
        if row.get("impact"):
            story["impact"] = _safe_str(row["impact"], 360)
        if row.get("statusText"):
            story["statusText"] = _safe_str(row["statusText"], 220)
        extra_sources_raw = row.get("extraSources")
        if isinstance(extra_sources_raw, list) and extra_sources_raw:
            es_out: list[dict[str, Any]] = []
            for es in extra_sources_raw[:6]:
                if not isinstance(es, dict):
                    continue
                lbl = _safe_str(es.get("label") or es.get("name") or _domain_label(_safe_url(es.get("url"))), 64)
                if not lbl:
                    continue
                es_out.append({
                    "label": lbl,
                    "url": _safe_url(es.get("url")),
                    "date": _safe_str(es.get("date") or "", 40) or None,
                    "articleTitle": _safe_str(es.get("articleTitle") or "", 140) or None,
                    "accessLevel": "full_article" if es.get("accessLevel") == "full_article" else "snippet",
                })
            if es_out:
                story["extraSources"] = es_out
        cleaned.append(story)
        if len(cleaned) >= 12:
            break

    if not cleaned:
        return None

    hero = cleaned[0]
    snippet_only_count = sum(1 for c in cleaned if c.get("accessLevel") != "full_article")
    computed_access_note = _safe_str(access_note, 320)
    if not computed_access_note and snippet_only_count > 0:
        if snippet_only_count == len(cleaned):
            computed_access_note = (
                "Berdasarkan snippet judul & tanggal dari hasil pencarian — isi artikel lengkap belum diakses."
                if lang == "id"
                else "Based on search snippets & headlines only — full article bodies were not fetched."
            )
        else:
            computed_access_note = (
                f"{snippet_only_count} dari {len(cleaned)} berita bersumber dari snippet pencarian."
                if lang == "id"
                else f"{snippet_only_count} of {len(cleaned)} stories come from search snippets."
            )

    source_entries: list[dict[str, Any]] = []
    seen_src_keys: set[tuple[str, str]] = set()
    for c in cleaned:
        for src_obj in (
            [{"label": c["source"], "url": c.get("url"), "date": c.get("date"), "articleTitle": c.get("articleTitle"), "accessLevel": c.get("accessLevel")}]
            + list(c.get("extraSources") or [])
        ):
            lbl = str(src_obj.get("label") or "").strip()
            url = str(src_obj.get("url") or "").strip()
            if not lbl:
                continue
            key = (lbl.casefold(), url.casefold())
            if key in seen_src_keys:
                continue
            seen_src_keys.add(key)
            rec: dict[str, Any] = {"label": lbl}
            if url:
                rec["url"] = url
            if src_obj.get("date"):
                rec["date"] = src_obj["date"]
            if src_obj.get("articleTitle"):
                rec["articleTitle"] = src_obj["articleTitle"]
            if src_obj.get("accessLevel"):
                rec["accessLevel"] = src_obj["accessLevel"]
            source_entries.append(rec)
            if len(source_entries) >= 16:
                break
        if len(source_entries) >= 16:
            break

    derived_topics = list(dict.fromkeys([t for t in (topics or []) if t] + [str(c["tag"]) for c in cleaned if c.get("tag")]))[:6]
    default_edition = (
        "EDISI BERITA / TEKNOLOGI"
        if re.search(r"\b(?:teknologi|tech|ai|chip|gpu|cpu|semiconductor|hardware|software)\b", (user_message or "") + " " + " ".join(c["title"] for c in cleaned), re.I)
        else "EDISI BERITA"
        if lang == "id"
        else "NEWSROOM EDITION"
    )
    if lang == "en" and default_edition == "EDISI BERITA / TEKNOLOGI":
        default_edition = "NEWS / TECHNOLOGY EDITION"

    out: dict[str, Any] = {
        "type": "news_editorial",
        "version": 1,
        "language": lang,
        "eyebrow": "EDISI BERITA" if lang == "id" else "NEWSROOM BRIEF",
        "editionLabel": _safe_str(edition_label, 56) or default_edition,
        "generatedAt": datetime.now(WIB).strftime("%d %b %Y, %H:%M WIB"),
        "headline": _safe_str(title, 160) or hero["title"],
        "summary": hero.get("summary") or (
            f"Merangkum {len(cleaned)} kabar bersumber dari {len(source_entries)} referensi."
            if lang == "id"
            else f"Tracking {len(cleaned)} sourced stories across {len(source_entries)} references."
        ),
        "heroStory": hero,
        "stories": cleaned[1:],
        "sources": source_entries,
        "follow_ups": (
            ["Bahas dampak berita utama", "Cari sumber pembanding", "Mana yang paling relevan buat gw?"]
            if lang == "id"
            else ["Analyze the lead story", "Check corroborating sources", "What changes next?"]
        ),
    }
    if computed_access_note:
        out["accessNote"] = computed_access_note
    if derived_topics:
        out["topics"] = derived_topics
    if timeline:
        out["timeline"] = timeline[:12]
    return out


_MD_LINK_RE = re.compile(r"\[([^\]]{1,120})\]\((https?://[^\s)\"'<>]+)\)")
_NUMBERED_STORY_START_RE = re.compile(r"(?m)^\s*(?:\*\*)?(\d{1,2})[.)]\s+(?:\*\*)?(.+?)(?:\*\*)?\s*$")
_SOURCE_LINE_RE = re.compile(r"(?i)(?:\*\*)?(?:sumber|sources?)\s*:(?:\*\*)?\s*(.+)")
_WHY_FIELD_RE = re.compile(
    r"(?i)(?:\*\*)?(?:kenapa\s+penting|why\s+it\s+matters)\s*:(?:\*\*)?\s*(.*?)(?=(?:\*\*)?(?:dampak|impact|status|sumber|sources?)\s*:|\Z)",
    re.DOTALL,
)
_IMPACT_FIELD_RE = re.compile(
    r"(?i)(?:\*\*)?(?:dampak|impact)\s*:(?:\*\*)?\s*(.*?)(?=(?:\*\*)?(?:status|kenapa\s+penting|why\s+it\s+matters|sumber|sources?)\s*:|\Z)",
    re.DOTALL,
)
_STATUS_FIELD_RE = re.compile(
    r"(?i)(?:\*\*)?(?:status)\s*:(?:\*\*)?\s*(.*?)(?=(?:\*\*)?(?:kenapa\s+penting|why\s+it\s+matters|dampak|impact|sumber|sources?)\s*:|\Z)",
    re.DOTALL,
)


def _strip_md_bold(text: str) -> str:
    return re.sub(r"\*{1,2}|_{1,2}", "", text or "").strip()


def _match_retrieved_item(
    title: str,
    urls: list[str],
    retrieved_items: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if not retrieved_items:
        return None
    url_set = {u.rstrip("/").casefold() for u in urls if u}
    for item in retrieved_items:
        iurl = str(item.get("url") or "").rstrip("/").casefold()
        if iurl and iurl in url_set:
            return item
    title_tokens = {tok for tok in re.findall(r"[a-z0-9]{3,}", title.casefold())}
    best_item = None
    best_score = 0
    for item in retrieved_items:
        itokens = {tok for tok in re.findall(r"[a-z0-9]{3,}", str(item.get("title") or "").casefold())}
        overlap = len(title_tokens & itokens)
        if overlap >= 2 and overlap > best_score:
            best_score = overlap
            best_item = item
    return best_item


def _infer_evidence_kind(status_text: str) -> str:
    low = (status_text or "").casefold()
    if any(w in low for w in ("spekulasi", "rumor", "speculat", "belum pasti")):
        return "speculation"
    if any(w in low for w in ("dugaan", "klaim", "allegation")):
        return "allegation"
    if any(w in low for w in ("berkembang", "developing", "diuji", "bertahap", "ongoing", "belum kelihatan", "partial")):
        return "analysis"
    return "confirmed"


def build_news_editorial_from_turn(
    reply_text: str,
    *,
    retrieved_items: list[dict[str, Any]] | None = None,
    user_message: str = "",
) -> dict[str, Any] | None:
    """Upgrade a news-turn prose reply into a structured, zero-fabrication `news_editorial` block.

    Preserves the model's analytical prose (whyItMatters, impact, statusText, honest snippet disclaimer)
    while anchoring URLs, dates, images, and accessLevel to real retrieved tool items.
    Returns `None` when the turn already has a valid `news_editorial` block or lacks sourced news.
    """
    text = str(reply_text or "").strip()
    if not text:
        return None
    if '"news_editorial"' in text and "```aoi-block" in text.lower():
        return None

    retrieved = list(retrieved_items or [])
    lang = _detect_lang(user_message)
    matches = list(_NUMBERED_STORY_START_RE.finditer(text))
    parsed_stories: list[dict[str, Any]] = []

    if len(matches) >= 1:
        lead_preamble = _strip_md_bold(text[: matches[0].start()].strip())
        snippet_mentioned = bool(re.search(r"snippet|cuplikan|bukan isi artikel|not full article", lead_preamble, re.I))
        for idx, m in enumerate(matches):
            raw_title = _strip_md_bold(m.group(2))
            if len(raw_title) < 8 or re.match(r"^(?:sumber|kenapa|dampak|status|catatan)\b", raw_title, re.I):
                continue
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            body = text[m.end():body_end].strip()
            # Stop trailing unrelated outro after last horizontal rule
            if idx == len(matches) - 1:
                body = re.split(r"\n\s*---\s*\n\s*(?!(?:\*\*)?(?:sumber|kenapa|dampak|status))", body, maxsplit=1)[0]

            links_in_body = [(lbl.strip(), url.strip()) for lbl, url in _MD_LINK_RE.findall(body)]
            src_line_match = _SOURCE_LINE_RE.search(body)
            source_line = src_line_match.group(1).strip() if src_line_match else ""
            src_links = [(lbl.strip(), url.strip()) for lbl, url in _MD_LINK_RE.findall(source_line)] if source_line else links_in_body
            urls = [u for _, u in src_links]
            matched = _match_retrieved_item(raw_title, urls, retrieved)

            why_m = _WHY_FIELD_RE.search(body)
            imp_m = _IMPACT_FIELD_RE.search(body)
            sta_m = _STATUS_FIELD_RE.search(body)
            why_txt = _safe_str(_strip_md_bold(why_m.group(1)), 360) if why_m else ""
            imp_txt = _safe_str(_strip_md_bold(imp_m.group(1)), 360) if imp_m else ""
            sta_txt = _safe_str(_strip_md_bold(sta_m.group(1)), 220) if sta_m else ""

            # Derive date from source line or matched item
            date_m = re.search(
                r"\b(?:\d{1,2}\s+(?:Jan|Feb|Mar|Apr|Mei|May|Jun|Jul|Agu|Aug|Sep|Okt|Oct|Nov|Des|Dec)[a-z]*\s+\d{4}(?:,\s*\d{1,2}:\d{2}\s*(?:WIB|WITA|WIT|UTC|GMT)?)?|sekitar\s+\d{1,2}\s+\w+\s+\d{4}|\d{4}-\d{2}-\d{2})\b",
                source_line,
                re.I,
            )
            pub_date = (date_m.group(0).strip() if date_m else None) or (matched.get("date") if matched else None)
            primary_lbl = (src_links[0][0] if src_links else "") or (matched.get("source") if matched else "")
            primary_url = (src_links[0][1] if src_links else None) or (matched.get("url") if matched else None)
            if not primary_lbl and not primary_url and not matched:
                # Require real attribution before elevating a numbered prose item into a news card
                continue
            primary_source = _strip_md_bold(re.split(r"\s*[—–-]\s*\d", primary_lbl)[0]) if primary_lbl else _domain_label(primary_url) or "Source"
            extra_sources = [
                {
                    "label": _strip_md_bold(re.split(r"\s*[—–-]\s*\d", lbl)[0]) or _domain_label(u) or "Source",
                    "url": u,
                    "date": (re.search(r"\d{1,2}\s+[A-Za-z]+\s+\d{4}", lbl).group(0) if re.search(r"\d{1,2}\s+[A-Za-z]+\s+\d{4}", lbl) else None),
                    "accessLevel": "snippet",
                }
                for lbl, u in src_links[1:6]
            ]

            summary_txt = ""
            if matched and matched.get("summary"):
                summary_txt = str(matched["summary"])
            elif why_txt:
                summary_txt = why_txt

            access_level = (
                "full_article"
                if (matched and matched.get("accessLevel") == "full_article" and not snippet_mentioned)
                else "snippet"
            )
            parsed_stories.append(
                {
                    "title": raw_title,
                    "articleTitle": (matched.get("articleTitle") if matched else None) or raw_title,
                    "summary": summary_txt,
                    "source": primary_source,
                    "date": pub_date,
                    "tag": matched.get("tag") if matched else None,
                    "url": primary_url,
                    "imageUrl": matched.get("imageUrl") if matched else None,
                    "whyItMatters": why_txt or None,
                    "impact": imp_txt or None,
                    "statusText": sta_txt or None,
                    "evidenceKind": _infer_evidence_kind(sta_txt),
                    "accessLevel": access_level,
                    "extraSources": extra_sources or None,
                }
            )

        if len(parsed_stories) >= 2 or (len(parsed_stories) == 1 and (parsed_stories[0].get("url") or parsed_stories[0].get("whyItMatters"))):
            access_note = lead_preamble[:320] if snippet_mentioned and lead_preamble else ""
            block_title = (
                f"Rangkuman {len(parsed_stories)} Berita Teknologi Terpenting"
                if lang == "id" and re.search(r"\b(?:teknologi|tech|ai|chip|hardware|semiconductor)\b", user_message, re.I)
                else f"Top {len(parsed_stories)} Tech News Briefing"
                if lang == "en" and re.search(r"\b(?:tech|technology|ai|chip|hardware)\b", user_message, re.I)
                else ""
            )
            return build_news_editorial_block(
                parsed_stories,
                title=block_title,
                user_message=user_message,
                access_note=access_note,
            )

    if retrieved:
        return build_news_editorial_block(retrieved, user_message=user_message)
    return None


def format_block_fence(block: dict[str, Any]) -> str:
    """Serialize a validated block into a clean `aoi-block` Markdown fence."""
    return "```aoi-block\n" + json.dumps(block, ensure_ascii=False, separators=(",", ":")) + "\n```"


def _recover_truncated_news_json(raw: str) -> dict[str, Any] | None:
    """Recover a truncated `news_editorial` JSON payload by trimming back to the last complete section."""
    if not raw or '"news_editorial"' not in raw:
        return None
    for key in ("sources", "timeline"):
        m = re.search(rf',\s*"{key}"\s*:', raw)
        if m:
            candidate = raw[: m.start()].rstrip().rstrip(",") + "\n}"
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict) and parsed.get("type") == "news_editorial":
                    return parsed
            except (json.JSONDecodeError, TypeError):
                pass
    stories_m = re.search(r'"stories"\s*:\s*\[', raw)
    if stories_m:
        search_from = stories_m.end()
        pos = len(raw)
        for _ in range(12):
            brace = raw.rfind("}", search_from, pos)
            if brace == -1:
                break
            candidate = raw[: brace + 1].rstrip().rstrip(",") + "]}"
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict) and parsed.get("type") == "news_editorial":
                    return parsed
            except (json.JSONDecodeError, TypeError):
                pos = brace
    return None


def repair_truncated_news_editorial_fence(
    reply_text: str,
    *,
    user_message: str = "",
) -> str:
    """If a `news_editorial` `aoi-block` fence is unclosed or truncated, salvage & normalize it."""
    text = str(reply_text or "")
    fence_m = re.search(r"```aoi-block[ \t]*\n", text, re.IGNORECASE)
    if not fence_m:
        return text
    body_start = fence_m.end()
    close_m = re.search(r"\n?```", text[body_start:])
    raw = text[body_start : body_start + close_m.start()] if close_m else text[body_start:]
    if '"news_editorial"' not in raw:
        return text
    if close_m:
        try:
            parsed = json.loads(raw.strip())
            if isinstance(parsed, dict) and parsed.get("type") == "news_editorial" and parsed.get("heroStory"):
                return text
        except (json.JSONDecodeError, TypeError):
            pass
    recovered = _recover_truncated_news_json(raw)
    if not recovered or not isinstance(recovered.get("heroStory"), dict):
        return text
    items = [recovered["heroStory"]] + [
        s for s in (recovered.get("stories") or []) if isinstance(s, dict)
    ]
    rebuilt = build_news_editorial_block(
        items,
        title=str(recovered.get("headline") or ""),
        user_message=user_message,
        edition_label=str(recovered.get("editionLabel") or ""),
        access_note=str(recovered.get("accessNote") or ""),
        topics=[str(t) for t in (recovered.get("topics") or []) if isinstance(t, str)],
        timeline=[t for t in (recovered.get("timeline") or []) if isinstance(t, dict)] or None,
    )
    if rebuilt is None:
        return text
    prefix = text[: fence_m.start()].rstrip()
    suffix = text[body_start + close_m.end() :].lstrip() if close_m else ""
    parts = [p for p in (prefix, format_block_fence(rebuilt), suffix) if p]
    return "\n\n".join(parts)


def compose_adaptive_tool_block(
    *,
    user_message: str,
    tools_invoked: list[str],
    tool_payloads: dict[str, Any],
) -> str | None:
    """Attempt deterministic rich block creation strictly from real tool outputs.

    Never fabricates data; returns `None` when no deterministic builder applies.
    """
    intent = classify_response_intent(user_message, tools_invoked=tools_invoked)
    if not intent["should_render_rich"]:
        return None

    if intent["category"] == "system_health":
        probe = tool_payloads.get("check_all_devices_health")
        if isinstance(probe, dict):
            blk = build_system_health_block(probe, user_message)
            if blk is not None:
                return format_block_fence(blk)

    if intent["category"] == "news":
        intel = tool_payloads.get("query_intel_nodes")
        if isinstance(intel, dict) and isinstance(intel.get("nodes"), list):
            blk = build_news_editorial_block(intel["nodes"], user_message=user_message)
            if blk is not None:
                return format_block_fence(blk)

    return None


# ---------------------------------------------------------------------------
# Universal Entity Reference & Multi-Turn Context Resolution
# ---------------------------------------------------------------------------

_AOI_FENCE_RE = re.compile(r"```aoi-block[ \t]*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)

_ORDINAL_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    (0, re.compile(r"\b(?:yang\s+pertama|pertama|kesatu|the\s+first(?:\s+one)?|first\s+(?:one|item|option|stop|product|story))\b", re.I)),
    (1, re.compile(r"\b(?:yang\s+kedua|kedua|the\s+second(?:\s+one)?|second\s+(?:one|item|option|stop|product|story))\b", re.I)),
    (2, re.compile(r"\b(?:yang\s+ketiga|ketiga|the\s+third(?:\s+one)?|third\s+(?:one|item|option|stop|product|story))\b", re.I)),
    (3, re.compile(r"\b(?:yang\s+keempat|keempat|the\s+fourth(?:\s+one)?|fourth\s+(?:one|item|option|stop|product|story))\b", re.I)),
    (-1, re.compile(r"\b(?:yang\s+terakhir|terakhir|the\s+last(?:\s+one)?|last\s+(?:one|item|option|stop|product|story))\b", re.I)),
)

_PREV_REF_RE = re.compile(
    r"\b(?:yang\s+tadi|tadi|itu\s+lagi|lokasi\s+itu|tempat\s+itu|kota\s+itu|daerah\s+itu|"
    r"that\s+(?:one|place|location|city|product|project|story)|same\s+(?:place|location|one)|"
    r"the\s+previous(?:\s+one)?)\b",
    re.I,
)


def extract_latest_aoi_block(messages: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Return the newest parsed `aoi-block` dict from recent assistant turns."""
    if not messages:
        return None
    for msg in reversed(messages[-8:]):
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        content = str(msg.get("content") or "")
        if "aoi-block" not in content.lower():
            continue
        matches = list(_AOI_FENCE_RE.finditer(content))
        for match in reversed(matches):
            try:
                parsed = json.loads(match.group(1).strip())
            except (json.JSONDecodeError, TypeError):
                continue
            if isinstance(parsed, dict) and parsed.get("type"):
                return parsed
    return None


def extract_entities_from_block(block: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract ordered, typed entities from any Adaptive Editorial block."""
    if not isinstance(block, dict):
        return []
    btype = str(block.get("type") or "")
    out: list[dict[str, Any]] = []

    if btype == "editorial_weather":
        for idx, loc in enumerate(block.get("locations") or []):
            if not isinstance(loc, dict):
                continue
            name = str(loc.get("name") or loc.get("display_name") or "").strip()
            if name:
                out.append({"kind": "location", "index": idx, "id": loc.get("id") or name.casefold(), "name": name, "data": loc})
    elif btype == "tech_comparison":
        for idx, prod in enumerate(block.get("products") or []):
            if isinstance(prod, dict) and prod.get("name"):
                out.append({"kind": "product", "index": idx, "id": str(prod["name"]).casefold(), "name": str(prod["name"]), "data": prod})
    elif btype == "news_editorial":
        hero = block.get("heroStory")
        if isinstance(hero, dict) and hero.get("title"):
            out.append({"kind": "story", "index": 0, "id": "story-0", "name": str(hero["title"]), "data": hero})
        for idx, st in enumerate(block.get("stories") or [], start=1):
            if isinstance(st, dict) and st.get("title"):
                out.append({"kind": "story", "index": idx, "id": f"story-{idx}", "name": str(st["title"]), "data": st})
    elif btype == "system_health_brief":
        for idx, node in enumerate(block.get("nodes") or []):
            if isinstance(node, dict) and node.get("name"):
                out.append({"kind": "node", "index": idx, "id": str(node["name"]).casefold(), "name": str(node["name"]), "data": node})
    elif btype == "project_brief":
        for idx, task in enumerate(block.get("tasks") or []):
            if isinstance(task, dict) and task.get("title"):
                out.append({"kind": "task", "index": idx, "id": f"task-{idx}", "name": str(task["title"]), "data": task})
        for idx, ms in enumerate(block.get("milestones") or []):
            if isinstance(ms, dict) and ms.get("title"):
                out.append({"kind": "milestone", "index": idx, "id": f"milestone-{idx}", "name": str(ms["title"]), "data": ms})
    elif btype == "travel_itinerary":
        for idx, stop in enumerate(block.get("routeStops") or []):
            if isinstance(stop, dict) and stop.get("name"):
                out.append({"kind": "stop", "index": idx, "id": str(stop["name"]).casefold(), "name": str(stop["name"]), "data": stop})
    elif btype == "finance_brief":
        for idx, cat in enumerate(block.get("categories") or []):
            if isinstance(cat, dict) and cat.get("label"):
                out.append({"kind": "category", "index": idx, "id": str(cat["label"]).casefold(), "name": str(cat["label"]), "data": cat})
    return out


def resolve_entity_reference(
    user_message: str,
    recent_messages: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Resolve follow-up entity references (names, ordinals, 'yang tadi') from the latest rich block."""
    raw = str(user_message or "").strip()
    if not raw or not recent_messages:
        return None
    block = extract_latest_aoi_block(recent_messages)
    if block is None:
        return None
    entities = extract_entities_from_block(block)
    if not entities:
        return None
    low = raw.casefold()

    # 1. Exact/substring matches against entity names (longest match first so specific names win)
    matched_by_name: list[dict[str, Any]] = []
    for ent in sorted(entities, key=lambda e: len(e["name"]), reverse=True):
        ename = ent["name"].casefold()
        if ename and re.search(rf"(?<![a-z0-9]){re.escape(ename)}(?![a-z0-9])", low):
            if not any(existing["id"] == ent["id"] for existing in matched_by_name):
                matched_by_name.append(ent)

    # 2. Ordinal references ("yang kedua", "yang pertama", "the last one")
    matched_by_ord: list[dict[str, Any]] = []
    for target_idx, pat in _ORDINAL_PATTERNS:
        if pat.search(raw):
            resolved_idx = (len(entities) - 1) if target_idx == -1 else target_idx
            if 0 <= resolved_idx < len(entities):
                ent = entities[resolved_idx]
                if not any(existing["id"] == ent["id"] for existing in matched_by_ord):
                    matched_by_ord.append(ent)

    combined = matched_by_name + [e for e in matched_by_ord if not any(x["id"] == e["id"] for x in matched_by_name)]
    if combined:
        return {
            "block_type": block.get("type"),
            "block": block,
            "entities": combined,
            "match_kind": "name" if matched_by_name else "ordinal",
        }

    # 3. Anaphoric reference ("lokasi yang tadi", "cek itu lagi") -> lead/only entity
    if _PREV_REF_RE.search(raw):
        lead_id = str(block.get("lead_location_id") or "").casefold()
        lead = next((e for e in entities if str(e["id"]).casefold() == lead_id), entities[0])
        return {
            "block_type": block.get("type"),
            "block": block,
            "entities": [lead],
            "match_kind": "anaphoric",
        }
    return None
