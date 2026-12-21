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


def build_news_editorial_block(
    items: list[dict[str, Any]],
    *,
    title: str = "",
    user_message: str = "",
) -> dict[str, Any] | None:
    """Build `news_editorial` strictly from real sourced articles/intel nodes."""
    lang = _detect_lang(user_message)
    cleaned: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for row in items or []:
        if not isinstance(row, dict):
            continue
        headline = _safe_str(row.get("title") or row.get("headline") or "", 160)
        if not headline:
            continue
        dedupe = headline.casefold()
        if dedupe in seen_titles:
            continue
        seen_titles.add(dedupe)
        sources = row.get("sources") if isinstance(row.get("sources"), list) else []
        src_name = _safe_str(row.get("source") or (sources[0].get("name") if sources and isinstance(sources[0], dict) else "") or "Source", 48)
        url = _safe_url(row.get("url") or (sources[0].get("url") if sources and isinstance(sources[0], dict) else None))
        image_url = _safe_url(row.get("imageUrl") or row.get("image_url") or row.get("thumbnail"))
        cleaned.append(
            {
                "title": headline,
                "summary": _safe_str(row.get("summary") or row.get("snippet") or row.get("excerpt") or "", 320),
                "source": src_name,
                "date": _safe_str(row.get("date") or row.get("published_at") or row.get("created_at") or "", 36) or None,
                "tag": _safe_str(row.get("tag") or row.get("category") or "", 28) or None,
                "url": url,
                "imageUrl": image_url,
                "evidenceKind": (
                    row.get("evidenceKind")
                    if row.get("evidenceKind") in {"confirmed", "analysis", "allegation", "speculation"}
                    else "confirmed"
                ),
            }
        )
        if len(cleaned) >= 8:
            break

    if not cleaned:
        return None

    hero = cleaned[0]
    source_list = list(dict.fromkeys(c["source"] for c in cleaned if c.get("source")))[:8]
    return {
        "type": "news_editorial",
        "version": 1,
        "language": lang,
        "eyebrow": "EDISI BERITA" if lang == "id" else "NEWSROOM BRIEF",
        "headline": _safe_str(title, 120) or hero["title"],
        "summary": hero.get("summary") or (
            f"Merangkum {len(cleaned)} kabar terverifikasi dari {len(source_list)} sumber."
            if lang == "id"
            else f"Tracking {len(cleaned)} sourced stories across {len(source_list)} publications."
        ),
        "heroStory": hero,
        "stories": cleaned[1:],
        "sources": [{"label": s} for s in source_list],
        "follow_ups": (
            ["Bahas dampak berita utama", "Cari sumber pembanding"]
            if lang == "id"
            else ["Analyze the lead story", "Check corroborating sources"]
        ),
    }


def format_block_fence(block: dict[str, Any]) -> str:
    """Serialize a validated block into a clean `aoi-block` Markdown fence."""
    return "```aoi-block\n" + json.dumps(block, ensure_ascii=False, separators=(",", ":")) + "\n```"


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
