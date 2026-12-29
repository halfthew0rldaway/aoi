"""Deterministic cognitive continuity helpers for AOI / Friday.

Pure domain module (must never import ``friday_api`` or ``bridge.api``).
Provides zero-LLM, deterministic primitives for:
- Universal natural-language command & lifecycle classification (ID + EN)
- Personal vocabulary & shorthand resolution
- Minimal-sufficient research depth selection
- Semantic content diffing (ignoring formatting/timestamp churn)
- Deterministic counterfactual scenario calculations
- Contextual Do Not Disturb notification routing
"""

from __future__ import annotations

import difflib
import re
from typing import Any


# ---------------------------------------------------------------------------
# 1. Universal Command Understanding (ID + EN)
# ---------------------------------------------------------------------------

_COMMAND_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "memory_opt_out",
        "transient_no_save",
        re.compile(
            r"\b(jangan\s+disimp[ae]n|jangan\s+simpan|don'?t\s+save|do\s+not\s+remember|off\s+the\s+record|lupakan\s+yang\s+tadi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cancellation",
        "dismiss_or_cancel",
        re.compile(
            r"\b(udah\s+nggak\s+perlu|gak\s+perlu\s+lagi|batalin|cancel\s+(that|the|this)|stop\s+monitoring|berhenti\s+pantau|drop\s+(that|the)\s+(idea|plan|task))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "resume_open_loop",
        "context_rehydration",
        re.compile(
            r"\b(lanjut(?:in|kan)?\s+(?:yang\s+)?(kemarin|tadi|sebelumnya)|(?:continue|pick\s+up|resume)\s+(?:(?:from|with)\s+)?(?:what\s+we\s+were\s+(?:doing|working\s+on|discussing)\s+)?(yesterday|last\s+time|earlier|where\s+we\s+left(?:\s+off)?)|sampai\s+mana\s+(tadi|kemarin)|balik\s+ke\s+topik)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "historical_compare",
        "historical_retrieval",
        re.compile(
            r"\b(bandingin\s+sama\s+yang\s+(pernah|kemarin)|compare\s+with\s+what\s+we\s+discussed|sama\s+pilihan\s+kemarin|dibanding\s+yang\s+dulu)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "counterfactual",
        "scenario_analysis",
        re.compile(
            r"\b(what\s+if|gimana\s+kalau|kalau\s+misalnya|andaikan|seandainya|simulasi\s+kalau|if\s+i\s+(reduce|change|postpone|switch|cut))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "monitoring",
        "persistent_watch",
        re.compile(
            r"\b(pantau\s+(harga|terus|update)|monitor\s+(price|this|for\s+updates)|kabarin\s+kalau\s+ada\s+update|cek\s+lagi\s+kalau\s+ada\s+update|track\s+price)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "scheduled_execution",
        "deferred_job",
        re.compile(
            r"\b(kerjain\s+.{0,30}\s+(nanti\s+malam|besok|pagi|jam\s+\d)|run\s+.{0,25}\s+(tonight|tomorrow|later|overnight)|jadwalkan\s+(riset|research|crawl))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reminder",
        "reminder_anchor",
        re.compile(
            r"\b(ingetin\s+(gw|gue|aku|saya)|remind\s+me|jangan\s+lupa\s+ingetin|pasang\s+pengingat|set\s+a\s+reminder)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "decision_support",
        "intention_candidate",
        re.compile(
            r"\b(simpan\s+.{0,30}\s+sebagai\s+kandidat|save\s+.{0,25}\s+as\s+(a\s+)?candidate|masuk(in|kan)\s+shortlist|worth\s+considering|masih\s+worth\s+it|bandingkan\s+opsi)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "task_creation",
        "task_record",
        re.compile(
            r"\b(tambah(kan|in)?\s+(ke\s+)?(task|tugas|todo)|create\s+a\s+task|bikin\s+task|catat\s+sebagai\s+tugas)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "document_generation",
        "artifact_build",
        re.compile(
            r"\b(buat(kan|in)?\s+(pdf|docx|pptx|xlsx|laporan|proposal|slide|deck)|generate\s+(a\s+)?(pdf|docx|report|slides|spreadsheet))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "research",
        "bounded_research",
        re.compile(
            r"\b(cari(in|kan)?\s+(laptop|monitor|iem|paper|jurnal|alternatif|referensi)|deep\s+research|riset\s+mendalam|literature\s+review|compare\s+.{2,40}\s+vs\s+)\b",
            re.IGNORECASE,
        ),
    ),
]


def classify_user_command(text: str) -> dict[str, Any]:
    """Classify natural-language request into an actionable execution lifecycle."""
    raw = (text or "").strip()
    if not raw:
        return {
            "command_kind": "conversation",
            "lifecycle": "direct_reply",
            "needs_rehydration": False,
            "is_hypothetical": False,
            "suppress_memory_write": False,
            "requires_approval": False,
            "confidence": 0.5,
        }

    matched_kind = "conversation"
    matched_lifecycle = "direct_reply"
    for kind, lifecycle, pattern in _COMMAND_PATTERNS:
        if pattern.search(raw):
            matched_kind = kind
            matched_lifecycle = lifecycle
            break

    is_hypothetical = matched_kind == "counterfactual" or bool(
        re.search(r"\b(hypothetical|misalkan|andai|just\s+imagine|pretend)\b", raw, re.IGNORECASE)
    )
    suppress_memory_write = matched_kind == "memory_opt_out" or is_hypothetical
    needs_rehydration = matched_kind in {
        "resume_open_loop",
        "historical_compare",
        "decision_support",
        "counterfactual",
    }
    requires_approval = matched_kind in {"monitoring", "scheduled_execution"} or bool(
        re.search(r"\b(delete\s+all|hapus\s+semua|kirim\s+email|send\s+email|deploy\s+now)\b", raw, re.IGNORECASE)
    )

    return {
        "command_kind": matched_kind,
        "lifecycle": matched_lifecycle,
        "needs_rehydration": needs_rehydration,
        "is_hypothetical": is_hypothetical,
        "suppress_memory_write": suppress_memory_write,
        "requires_approval": requires_approval,
        "confidence": 0.88 if matched_kind != "conversation" else 0.72,
    }


# ---------------------------------------------------------------------------
# 2. Personal Vocabulary & Shorthand Resolution (ID + EN)
# ---------------------------------------------------------------------------

DEFAULT_PERSONAL_VOCABULARY: dict[str, dict[str, str]] = {
    "aoi": {
        "canonical": "AOI (Personal Intelligence OS)",
        "category": "project",
        "meaning": "Bleu's self-hosted Personal Intelligence OS running on VPS with React SPA + FastAPI bridge",
    },
    "friday": {
        "canonical": "Friday",
        "category": "assistant",
        "meaning": "AOI's primary conversational intelligence assistant",
    },
    "kulon": {
        "canonical": "KULON (UNDIRA Moodle LMS)",
        "category": "academic",
        "meaning": "Universitas Dian Nusantara online learning portal for assignments, schedules, and courses",
    },
    "sempro": {
        "canonical": "Seminar Proposal (Sempro)",
        "category": "academic",
        "meaning": "Undergraduate thesis proposal defense seminar",
    },
    "ta": {
        "canonical": "Tugas Akhir (TA)",
        "category": "academic",
        "meaning": "Final undergraduate thesis / capstone project",
    },
    "capstone": {
        "canonical": "Capstone Project",
        "category": "academic",
        "meaning": "Applied final-year engineering / software capstone project",
    },
    "kp": {
        "canonical": "Kerja Praktik (KP)",
        "category": "academic",
        "meaning": "Mandatory university internship / industrial practicum",
    },
    "reimbursement": {
        "canonical": "Reimbursement",
        "category": "finance",
        "meaning": "Expense claim / repayment tracking for work or campus costs",
    },
    "pocketdock": {
        "canonical": "PocketDock",
        "category": "feature",
        "meaning": "AOI's local task & schedule list",
    },
    "pinboard": {
        "canonical": "Session Pinboard",
        "category": "feature",
        "meaning": "AOI's spatial kanban/grid board for pinned chat, research, and artifact cards",
    },
}


def resolve_personal_vocabulary(
    text: str,
    custom_glossary: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Resolve known personal/academic/project shorthand appearing in ``text``."""
    if not text:
        return []
    glossary = dict(DEFAULT_PERSONAL_VOCABULARY)
    if custom_glossary:
        for k, v in custom_glossary.items():
            glossary[k.lower().strip()] = v

    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for term, meta in glossary.items():
        if not term or term in seen:
            continue
        if re.search(rf"\b{re.escape(term)}\b", text, re.IGNORECASE):
            seen.add(term)
            found.append(
                {
                    "term": term,
                    "canonical": meta.get("canonical", term),
                    "category": meta.get("category", "general"),
                    "meaning": meta.get("meaning", ""),
                }
            )
    return found


# ---------------------------------------------------------------------------
# 3. Personalized Research Depth Selector
# ---------------------------------------------------------------------------

def select_research_depth(
    text: str,
    command_kind: str = "conversation",
    *,
    override: str | None = None,
) -> dict[str, Any]:
    """Choose the smallest sufficient research depth for a user query."""
    allowed = {
        "factual_quick": {"max_sources": 2, "use_browser": False, "budget_tier": "minimal"},
        "current_verify": {"max_sources": 3, "use_browser": False, "budget_tier": "low"},
        "comparison": {"max_sources": 5, "use_browser": False, "budget_tier": "medium"},
        "technical": {"max_sources": 6, "use_browser": True, "budget_tier": "medium"},
        "recommendation": {"max_sources": 6, "use_browser": False, "budget_tier": "medium"},
        "literature_review": {"max_sources": 10, "use_browser": False, "budget_tier": "high"},
        "deep_investigation": {"max_sources": 12, "use_browser": True, "budget_tier": "high"},
    }
    if override and override in allowed:
        return {"depth": override, **allowed[override], "reason": "explicit_user_override"}

    lower = (text or "").lower()
    if re.search(r"\b(literature\s+review|systematic\s+review|jurnal|paper|sitasi|ieee|arxiv|openalex)\b", lower):
        depth = "literature_review"
    elif re.search(r"\b(deep\s+research|riset\s+mendalam|investigasi\s+lengkap|comprehensive)\b", lower):
        depth = "deep_investigation"
    elif re.search(r"\b(vs|versus|banding(kan|in)|compare|perbandingan)\b", lower):
        depth = "comparison"
    elif re.search(r"\b(rekomendasi|recommend|worth\s+it|bagus\s+mana|pilih\s+mana|kandidat)\b", lower):
        depth = "recommendation"
    elif re.search(r"\b(error|bug|crash|bsod|shutdown|kernel|docker|nginx|systemd|benchmark|vram)\b", lower):
        depth = "technical"
    elif re.search(r"\b(terbaru|hari\s+ini|sekarang|harga|price|latest|current|rilis|release)\b", lower):
        depth = "current_verify"
    elif command_kind == "research":
        depth = "comparison"
    else:
        depth = "factual_quick"

    return {"depth": depth, **allowed[depth], "reason": f"classified:{command_kind}"}


# ---------------------------------------------------------------------------
# 4. Semantic Diff (Deterministic Content Change Detection)
# ---------------------------------------------------------------------------

_WHITESPACE_RE = re.compile(r"\s+")
_TIMESTAMP_NOISE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(Z|[+-]\d{2}:?\d{2})?\b"
)
_NUMBER_OR_DATE_RE = re.compile(
    r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|rp\.?\s?[\d.,]+|\$[\d.,]+|\d+(?:\.\d+)?%)\b",
    re.IGNORECASE,
)


def _normalize_clauses(text: str) -> list[str]:
    cleaned = _TIMESTAMP_NOISE_RE.sub("", text or "")
    raw_lines = re.split(r"[\r\n]+|(?<=[.!?])\s+", cleaned)
    clauses: list[str] = []
    for line in raw_lines:
        norm = _WHITESPACE_RE.sub(" ", line).strip(" \t-•*")
        if len(norm) >= 3:
            clauses.append(norm)
    return clauses


def compute_semantic_diff(
    old_text: str,
    new_text: str,
    *,
    old_meta: dict[str, Any] | None = None,
    new_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare two text revisions while ignoring pure formatting/timestamp churn."""
    old_clauses = _normalize_clauses(old_text)
    new_clauses = _normalize_clauses(new_text)

    old_set = {c.lower(): c for c in old_clauses}
    new_set = {c.lower(): c for c in new_clauses}

    added = [c for k, c in new_set.items() if k not in old_set]
    removed = [c for k, c in old_set.items() if k not in new_set]

    ratio = difflib.SequenceMatcher(
        None,
        " ".join(old_clauses).lower(),
        " ".join(new_clauses).lower(),
    ).ratio()

    old_nums = set(m.group(0).lower() for m in _NUMBER_OR_DATE_RE.finditer(old_text or ""))
    new_nums = set(m.group(0).lower() for m in _NUMBER_OR_DATE_RE.finditer(new_text or ""))
    numeric_or_date_changed = old_nums != new_nums

    if not added and not removed:
        metadata_only = bool(old_meta != new_meta)
        return {
            "material_change": False,
            "change_kind": "metadata_or_formatting_only" if metadata_only else "unchanged",
            "similarity": round(ratio, 4),
            "numeric_or_date_changed": False,
            "added_points": [],
            "removed_points": [],
            "summary": "No substantive content change detected (formatting or metadata only).",
        }

    change_kind = (
        "deadline_or_value_change"
        if numeric_or_date_changed
        else ("major_revision" if ratio < 0.72 else "content_update")
    )
    summary_parts: list[str] = []
    if added:
        summary_parts.append(f"{len(added)} added clause(s)")
    if removed:
        summary_parts.append(f"{len(removed)} removed clause(s)")
    if numeric_or_date_changed:
        summary_parts.append("dates/numbers changed")

    return {
        "material_change": True,
        "change_kind": change_kind,
        "similarity": round(ratio, 4),
        "numeric_or_date_changed": numeric_or_date_changed,
        "added_points": added[:8],
        "removed_points": removed[:8],
        "summary": "; ".join(summary_parts).capitalize() + ".",
    }


# ---------------------------------------------------------------------------
# 5. Deterministic Counterfactual Scenario Calculator
# ---------------------------------------------------------------------------

def evaluate_counterfactual(scenario_type: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run exact deterministic math for common personal decision scenarios.

    Never fabricates missing personal data — explicitly reports missing inputs
    and labels all assumptions.
    """
    kind = (scenario_type or "").strip().lower()
    p = params or {}

    if kind == "subscription_compare":
        current_monthly = float(p.get("current_monthly", 0) or 0)
        alt_monthly = float(p.get("alternative_monthly", 0) or 0)
        months = max(1, int(p.get("months", 12) or 12))
        switching_cost = float(p.get("switching_cost", 0) or 0)
        currency = str(p.get("currency") or "USD")
        monthly_delta = round(alt_monthly - current_monthly, 2)
        horizon_delta = round(monthly_delta * months + switching_cost, 2)
        breakeven_months = (
            round(switching_cost / abs(monthly_delta), 1)
            if monthly_delta < 0 and switching_cost > 0
            else (0.0 if monthly_delta < 0 else None)
        )
        return {
            "scenario_type": kind,
            "deterministic": True,
            "currency": currency,
            "metrics": {
                "current_total": round(current_monthly * months, 2),
                "alternative_total": round(alt_monthly * months + switching_cost, 2),
                "monthly_delta": monthly_delta,
                "horizon_delta": horizon_delta,
                "breakeven_months": breakeven_months,
            },
            "assumptions": [
                f"Evaluated over {months} month(s) assuming flat pricing.",
                "Does not model unannounced provider rate limits or model-quality shifts.",
            ],
            "missing_inputs": [
                k for k in ("current_monthly", "alternative_monthly") if k not in p
            ],
        }

    if kind == "weekly_hours":
        current_work = float(p.get("current_work_hours", 0) or 0)
        new_work = float(p.get("new_work_hours", current_work) or 0)
        sleep_hours = float(p.get("sleep_hours_per_week", 56) or 56)
        fixed_hours = float(p.get("fixed_commitments_hours", 0) or 0)
        hourly_rate = p.get("hourly_rate")
        freed_hours = round(current_work - new_work, 2)
        available_focus = round(max(0.0, 168.0 - sleep_hours - fixed_hours - new_work), 2)
        income_delta = (
            round((new_work - current_work) * float(hourly_rate) * 4.33, 2)
            if hourly_rate is not None
            else None
        )
        missing = []
        if hourly_rate is None:
            missing.append("hourly_rate (income impact omitted instead of guessed)")
        return {
            "scenario_type": kind,
            "deterministic": True,
            "metrics": {
                "freed_hours_per_week": freed_hours,
                "available_focus_hours_per_week": available_focus,
                "estimated_monthly_income_delta": income_delta,
            },
            "assumptions": [
                f"168h week minus {sleep_hours}h sleep and {fixed_hours}h fixed commitments.",
                "Monthly factor uses 4.33 weeks/month when hourly_rate is explicitly supplied.",
            ],
            "missing_inputs": missing,
        }

    if kind == "budget_allocation":
        total_budget = float(p.get("total_budget", 0) or 0)
        items = p.get("items") if isinstance(p.get("items"), list) else []
        allocated = 0.0
        breakdown: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            cost = float(item.get("cost", 0) or 0)
            allocated += cost
            breakdown.append(
                {
                    "name": str(item.get("name") or "Item"),
                    "cost": round(cost, 2),
                    "share_pct": round((cost / total_budget) * 100, 1) if total_budget > 0 else 0.0,
                }
            )
        remaining = round(total_budget - allocated, 2)
        return {
            "scenario_type": kind,
            "deterministic": True,
            "metrics": {
                "total_budget": round(total_budget, 2),
                "allocated": round(allocated, 2),
                "remaining": remaining,
                "over_budget": remaining < 0,
                "utilization_pct": round((allocated / total_budget) * 100, 1) if total_budget > 0 else 0.0,
            },
            "breakdown": breakdown,
            "assumptions": ["Uses only explicitly provided item costs and total_budget."],
            "missing_inputs": ["total_budget"] if total_budget <= 0 else [],
        }

    return {
        "scenario_type": kind or "unknown",
        "deterministic": False,
        "metrics": {},
        "assumptions": [],
        "missing_inputs": ["Supported deterministic types: subscription_compare, weekly_hours, budget_allocation"],
    }


# ---------------------------------------------------------------------------
# 6. Contextual Do Not Disturb Policy
# ---------------------------------------------------------------------------

def evaluate_contextual_dnd(
    *,
    hour_wib: int,
    quiet_start: int = 23,
    quiet_end: int = 7,
    in_calendar_event: bool = False,
    focus_mode: bool = False,
    urgency: str = "normal",
    dismissed_before: bool = False,
    hourly_sent: int = 0,
    hourly_budget: int = 3,
) -> dict[str, Any]:
    """Decide whether a notification should deliver, defer, group, or suppress."""
    if dismissed_before:
        return {"action": "suppress", "reason": "previously_dismissed"}

    urg = (urgency or "normal").lower()
    if urg == "urgent":
        return {"action": "deliver", "reason": "explicit_urgent_escalation"}

    in_quiet = (
        (hour_wib >= quiet_start or hour_wib < quiet_end)
        if quiet_start > quiet_end
        else (quiet_start <= hour_wib < quiet_end)
    )
    if in_quiet:
        return {"action": "defer", "reason": "quiet_hours"}
    if in_calendar_event:
        return {"action": "defer", "reason": "active_calendar_event"}
    if focus_mode:
        return {"action": "group_briefing", "reason": "active_focus_session"}
    if hourly_sent >= hourly_budget:
        return {"action": "group_briefing", "reason": "notification_budget_reached"}

    return {"action": "deliver", "reason": "available"}


# ---------------------------------------------------------------------------
# 7. Operational Self-Awareness: Architectural Intent & OpenClaw Reconciliation
# ---------------------------------------------------------------------------

ARCHITECTURAL_INTENT_CATALOG: list[dict[str, Any]] = [
    {
        "id": "friday_chat_orchestration",
        "label": "Friday Chat & Dynamic Tool Orchestration",
        "category": "core",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/friday_chat.py + bridge/friday_tools.py",
        "purpose": "Primary conversational interface with selective tool discovery (92-100% schema savings), SSE streaming, Context Lens, and signed references.",
        "original_problem": "Static prompt stuffing wasted tokens and caused weak tool routing on constrained VPS hosts.",
        "user_benefit": "Fast, grounded responses with low token cost and truthful fallback reporting.",
        "associated_tools": ["discover_capabilities", "inspect_aoi_capabilities"],
        "constraints": ["Ariaseta LLM router primary; GEMINI_API_KEY reserved strictly for voice."],
        "fallback": "Ariaseta -> paired OpenClaw gateway -> Ollama -> evidence_summary -> offline brain.",
        "non_goals": ["Unbounded autonomous code modification", "Injecting every tool schema on every turn"],
    },
    {
        "id": "continuous_intelligence",
        "label": "Continuous Intelligence (Intentions, Open Loops, Outcomes, Counterfactuals)",
        "category": "cognitive",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/personal_os.py + bridge/cognitive_continuity.py",
        "purpose": "Track ongoing multi-week user intentions, non-task open loops, execution vs. real-world outcome separation, dependencies, and deterministic counterfactual scenarios.",
        "original_problem": "Separate chats lost thread continuity, equated tool execution with user success, and risked promoting hypotheticals to facts.",
        "user_benefit": "Friday resumes unfinished work cleanly ('lanjut yang kemarin') and learns from real outcomes without token bloat.",
        "associated_tools": ["manage_friday_memory", "manage_pocketdock_tasks"],
        "constraints": ["Selective rehydration <= 750 chars only when relevant; hypotheticals never mutate durable facts."],
        "fallback": "Deterministic local SQLite queries + zero-LLM calculators.",
        "non_goals": ["Separate database", "Running a critic LLM on every reply"],
    },
    {
        "id": "cognitive_memory",
        "label": "Cognitive Memory, Episodic FTS5 & Salience",
        "category": "memory",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/learning_engine.py (aoi_learning.db)",
        "purpose": "Authoritative store for personal facts (with evidence quality & salience), episodic FTS5 history, reflective lessons, source trust, and contradiction review.",
        "original_problem": "Flat chat history mixed stale claims, hypotheticals, and protected identity.",
        "user_benefit": "Accurate temporal recall, reversible archive/restore, and Tier 0/1 protected identity safety.",
        "associated_tools": ["manage_friday_memory", "search_second_brain"],
        "constraints": ["Tier 0 identity and Tier 1 sensitive facts cannot be mutated autonomously."],
        "fallback": "SQLite FTS5 remains authoritative even when Qdrant vector recall is offline.",
        "non_goals": ["Permanent autonomous deletion", "Model fine-tuning"],
    },
    {
        "id": "web_intelligence",
        "label": "Native Web Intelligence & On-Demand Headless Browser",
        "category": "research",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/web_intelligence.py + bridge/web_intel/browser.py",
        "purpose": "Multi-provider web search, ETag/304 cached HTTP extraction, persistent research sessions, and on-demand sandboxed Playwright browsing.",
        "original_problem": "Single-provider search failed frequently and JS-rendered pages returned empty HTML.",
        "user_benefit": "Reliable grounded research with hop-by-hop SSRF protection and bounded browser memory (~230 MB peak, never resident).",
        "associated_tools": ["web_search", "fetch_webpage", "browse_page", "research_grounded", "run_deep_research", "digest_url"],
        "constraints": ["All URLs pass hop-by-hop SSRF validation; rendered web text is untrusted evidence."],
        "fallback": "When daily browser budget is exhausted, browse_page degrades cleanly to lightweight HTTP fetch.",
        "non_goals": ["Resident headless Chromium daemon", "Bypassing SSRF or CAPTCHA gates"],
    },
    {
        "id": "document_extraction",
        "label": "Native Document Extraction & Local OCR",
        "category": "documents",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/ocr_engine.py + bridge/friday_chat.py + bridge/google_workspace.py",
        "purpose": "Extract text and visual evidence from PDFs, DOCX, Google Docs, images (with tiled OCR + vision), audio, and short videos directly in AOI.",
        "original_problem": "Needed reliable private document & attachment analysis without third-party SaaS plugins.",
        "user_benefit": "Works natively in chat uploads and Google Drive previews with 6 MB in-memory safety bounds.",
        "associated_tools": ["discover_google_drive", "search_google_drive_knowledge"],
        "constraints": ["Encoded uploads capped at 6 MB; processed in memory."],
        "fallback": "Local OCR + PyPDF/DOCX extraction works even if remote vision is unavailable.",
        "non_goals": ["Installing redundant OpenClaw document-extract plugin"],
    },
    {
        "id": "media_intelligence",
        "label": "Native Media Intelligence & oEmbed Deck",
        "category": "media",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/media_engine.py + src/lib/media-embed.ts",
        "purpose": "Search and analyze media links, YouTube/Spotify embeds, and public oEmbed metadata cleanly.",
        "original_problem": "Heavy third-party scrapers broke frequently and bloated responses.",
        "user_benefit": "Fast, safe YouTube/Spotify previews and metadata without downloading audiovisual streams.",
        "associated_tools": ["search_media", "analyze_media"],
        "constraints": ["Metadata-only oEmbed for inbox resolver; never downloads protected audiovisual streams."],
        "fallback": "Direct public oEmbed + lazy click-to-play embeds.",
        "non_goals": ["Configuring redundant agntdata-youtube OpenClaw plugin"],
    },
    {
        "id": "artifact_generation",
        "label": "Native Artifact Generation & Signed Delivery",
        "category": "artifacts",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/artifacts/",
        "purpose": "Generate, validate, convert, preview, and deliver native PDF, DOCX, XLSX, PPTX, charts, and QR artifacts.",
        "original_problem": "Raw markdown chat output could not be handed in directly as polished academic or project deliverables.",
        "user_benefit": "Downloadable, revision-tracked files with private signed auth and optional Drive upload.",
        "associated_tools": ["create_artifact", "revise_artifact", "convert_artifact", "deliver_artifact", "get_artifact_capabilities"],
        "constraints": ["Private artifact bytes always require require_private_artifact_auth."],
        "fallback": "Markdown/HTML inline preview drawer when binary conversion is unavailable.",
        "non_goals": ["Public unauthenticated artifact hosting"],
    },
    {
        "id": "google_workspace",
        "label": "Native Multi-Account Google Workspace (OAuth 2.0 + PKCE)",
        "category": "workspace",
        "execution_environment": "external_oauth_api",
        "authoritative_owner": "bridge/google_workspace.py",
        "purpose": "Isolated college_workspace and personal_drive OAuth 2.0 + PKCE integration for Drive Explorer, Docs, read-only Gmail, opt-in Calendar, and selective FTS5 indexing.",
        "original_problem": "Needed strict separation between university and personal Google accounts with sealed server-side tokens.",
        "user_benefit": "Actionable signed chat references to real Drive files, emails, and calendar events.",
        "associated_tools": ["discover_google_drive", "search_google_drive_knowledge", "get_college_workspace_updates", "google_workspace_status", "google_drive_action", "google_gmail_search", "google_calendar_manage"],
        "constraints": ["Server-side sealed tokens; Gmail stays read-only and explicit per query."],
        "fallback": "Cached FTS5 index for selected files; prompts reauth cleanly if Testing-mode token expires.",
        "non_goals": ["Enabling redundant OpenClaw Google provider plugin"],
    },
    {
        "id": "kulon_campus_sync",
        "label": "KULON Academic Synchronization",
        "category": "academic",
        "execution_environment": "opportunistic_local_mesh",
        "authoritative_owner": "bridge/campus_engine.py + worker/kulon_worker.py",
        "purpose": "Maintain accurate awareness of UNDIRA KULON assignments, deadlines, and schedules to prevent missed coursework.",
        "original_problem": "Moodle portal requires authenticated local/campus session and credentials stay in OS vault.",
        "user_benefit": "Deadlines surface in Today Workbench and briefings even when local devices later go offline.",
        "associated_tools": ["get_campus_schedule"],
        "constraints": ["Hash-verified crawler + OS-vault credentials; redirects to login report reauth_required."],
        "fallback": "SnapshotStore preserves the most recent successful campus snapshot when workers are offline.",
        "non_goals": ["Storing raw campus passwords in VPS .env or CI logs"],
    },
    {
        "id": "compute_mesh",
        "label": "Hybrid Compute Mesh (Opportunistic Local Workers)",
        "category": "compute",
        "execution_environment": "opportunistic_local_mesh",
        "authoritative_owner": "bridge/compute_mesh.py",
        "purpose": "Opportunistically offload local-only or heavyweight jobs to authorized Windows Desktop / Fedora laptop workers without requiring them to stay powered on.",
        "original_problem": "Cloud VPS hosts cannot run local desktop OS commands directly, yet personal PCs are not on 24/7.",
        "user_benefit": "Seamless lease-based local execution when a PC is awake, with zero impact on VPS availability when offline.",
        "associated_tools": ["check_all_devices_health", "control_desktop_pc", "control_fedora"],
        "constraints": ["Separately revocable device credentials; offline workers never block VPS-immediate tasks."],
        "fallback": "VPS executes all ordinary chat, web research, browser, vector, artifact, and Google tasks independently.",
        "non_goals": ["Requiring local PCs to remain online for ordinary Friday assistance"],
    },
    {
        "id": "knowledge_curation_intel",
        "label": "Intel Feed, Knowledge Curation & Watchtower",
        "category": "knowledge",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/intel_engine.py (intel_brain.db)",
        "purpose": "Curate verified, deduplicated briefings and monitor high-signal topics, hardware prices, and host safety thresholds.",
        "original_problem": "Raw RSS/search feeds caused noisy duplicates and unverified claims.",
        "user_benefit": "Quality-focused editorial briefings, tombstoned retention, and disk/RAM safety guards.",
        "associated_tools": ["query_intel_nodes", "list_intel_nodes", "trigger_intel_crawl", "manage_watchlist", "crawl_custom_topic"],
        "constraints": ["Quality over node count; user watchlists are never silently deleted."],
        "fallback": "Manual crawl or targeted web_search when scheduled feeds are paused.",
        "non_goals": ["Maximizing raw node count or spamming alerts"],
    },
    {
        "id": "resource_coordinator",
        "label": "VPS ResourceCoordinator & Workload Admission",
        "category": "operations",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/runtime_resources.py",
        "purpose": "Preserve host VPS stability during concurrent Playwright, ONNX vector, and background crawl workloads.",
        "original_problem": "Concurrent browser + embedding + crawl spikes risked OOM kills on constrained VPS hosts.",
        "user_benefit": "Responsive Friday chat even under load, with graceful admission control and idle ONNX reclamation.",
        "associated_tools": ["run_friday_doctor", "run_sentinel_scan"],
        "constraints": ["Never add permanent heavy daemons or Redis without measured justification."],
        "fallback": "Defers background dreaming/indexing before throttling interactive chat.",
        "non_goals": ["Unbounded parallel heavyweight workers"],
    },
    {
        "id": "credentials_vault",
        "label": "Encrypted Credentials Vault (Fernet PBKDF2)",
        "category": "operations",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/vault_engine.py",
        "purpose": "Centralized encrypted-at-rest vault for VPS IPs/SSH, API keys, web logins, cloud accounts, and DB credentials.",
        "original_problem": "Credentials were scattered across local markdown files, .env files, and PocketDock.",
        "user_benefit": "Zero-leak search, 30s auto-hide reveal, version history, rotation reminders, and guarded owner-only chat store/reveal.",
        "associated_tools": ["manage_vault"],
        "constraints": ["Never return plaintext secrets in list/search; chat reveal requires explicit owner intent + audit log."],
        "fallback": "UI Vault dashboard with encrypted passphrase JSON export/import.",
        "non_goals": ["Exposing plaintext secrets to untrusted web prompts"],
    },
    {
        "id": "aoi_beam",
        "label": "AOI Beam (2-Way AirDrop AOI ⇄ Telegram & Snippets)",
        "category": "personal_os",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/beam_engine.py",
        "purpose": "Seamless 2-way file, audio, code/HTML/prompt snippet transfer between AOI Web, Friday Chat attachments, and Telegram.",
        "original_problem": "Moving arbitrary files/snippets between devices and Telegram required manual workarounds.",
        "user_benefit": "4 MB resumable uploads, SHA-256 verification, auto <=45 MB direct Telegram vs >45 MB signed links, and chat attachment beaming.",
        "associated_tools": ["manage_beam"],
        "constraints": ["Enforce storage quota, TTL expiry, and signed download tokens."],
        "fallback": "Local drop + signed HTTPS download link when Telegram Bot API file limits apply.",
        "non_goals": ["Public unauthenticated file hosting"],
    },
    {
        "id": "token_ops_control",
        "label": "Token Usage Telemetry & Core Ops Scheduler",
        "category": "operations",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/control_center.py",
        "purpose": "Real LLM token tracking over time, WIB active-hours scheduling, daily token caps, and real Pause/Resume/Freeze-All controls.",
        "original_problem": "Background engines lacked unified token visibility and live active-hours scheduling.",
        "user_benefit": "Every core AOI engine has humanizer + technical names, live state badges, daily token cap auto-pause, and chat/UI controls.",
        "associated_tools": ["manage_aoi_control_and_hub"],
        "constraints": ["Pause/Resume and WIB schedules must gate real runtime loops, never cosmetic toggles."],
        "fallback": "Emergency Freeze All Background kill-switch keeps Friday Chat responsive.",
        "non_goals": ["Cosmetic-only dashboard switches"],
    },
    {
        "id": "automation_hub",
        "label": "Automation Hub (Beszel Fleet, Renewals, Watchers & Direct Kulon 24/7)",
        "category": "operations",
        "execution_environment": "vps_immediate",
        "authoritative_owner": "bridge/automation_hub.py",
        "purpose": "Unified multi-VPS Beszel monitoring, Vault expiry/renewal radar, polite SSRF-guarded web watchers, and direct 24/7 UNDIRA Kulon probing from Indonesia VPS.",
        "original_problem": "Infrastructure health, credential renewals, and campus reachability were fragmented.",
        "user_benefit": "Live VPS fleet metrics, proactive renewal alerts, and direct Batam-to-Kulon access without Cloudflare geo-blocks.",
        "associated_tools": ["manage_aoi_control_and_hub", "get_campus_schedule"],
        "constraints": ["All watcher URLs pass hop-by-hop SSRF validation."],
        "fallback": "Falls back to cached snapshots when external targets are temporarily unreachable.",
        "non_goals": ["Aggressive scraping or bypassing anti-bot protections"],
    },
]


OPENCLAW_RECONCILIATION_MAP: dict[str, dict[str, str]] = {
    "document-extract": {
        "status": "redundant",
        "preferred_implementation": "Native AOI document_extraction (bridge/ocr_engine.py + PDF/DOCX/Google Docs extractor)",
        "reason": "AOI already extracts PDFs, DOCX, images (with tiled OCR + vision), audio, and Google Docs natively in memory.",
        "action": "Keep unconfigured; do not enable redundant plugin.",
    },
    "web-readability": {
        "status": "redundant",
        "preferred_implementation": "Native AOI web_intelligence (bridge/web_intelligence.py + web_intel/extract.py + Playwright browse_page)",
        "reason": "AOI already performs SSRF-guarded extraction, ETag/304 caching, and on-demand Playwright rendering natively.",
        "action": "Keep unconfigured; do not enable redundant plugin.",
    },
    "agntdata-youtube": {
        "status": "redundant",
        "preferred_implementation": "Native AOI media_intelligence (bridge/media_engine.py + public oEmbed + Studio Media Deck)",
        "reason": "AOI already supports YouTube search, video/playlist embeds, and metadata natively without third-party API keys.",
        "action": "Keep unconfigured; do not enable redundant plugin.",
    },
    "google": {
        "status": "redundant",
        "preferred_implementation": "Native AOI google_workspace (bridge/google_workspace.py multi-account OAuth 2.0 + PKCE)",
        "reason": "AOI has dedicated isolated college_workspace + personal_drive OAuth2/PKCE with Drive, Docs, Gmail, Calendar, and FTS5.",
        "action": "Keep unconfigured; native AOI Google Workspace is authoritative.",
    },
    "code-mode-quickjs": {
        "status": "intentionally_disabled",
        "preferred_implementation": "Native AOI deterministic Python calculators (cognitive_continuity.evaluate_counterfactual) + Artifacts",
        "reason": "Optional JS sandbox not needed for current personal workflows; avoids extra attack surface.",
        "action": "Leave disabled unless an explicit JS-sandbox task requires it.",
    },
    "microsoft": {
        "status": "intentionally_disabled",
        "preferred_implementation": "Native AOI google_workspace + kulon_campus_sync",
        "reason": "No Microsoft 365 account is configured in Bleu's workflow.",
        "action": "Leave disabled until explicitly requested.",
    },
}


def scan_live_runtime_self_profile() -> dict[str, Any]:
    """Dynamically introspect current host hardware, registered native tools, and active runtime modules.

    Zero external dependencies, zero LLM calls — ensures Friday NEVER cites stale hardcoded VPS specs
    or forgets newly added modules/tools after migrations or feature additions.
    """
    import os
    import platform
    import shutil
    import socket
    from pathlib import Path

    ram_total_gb = 0.0
    ram_avail_gb = 0.0
    try:
        meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
        vals: dict[str, int] = {}
        for line in meminfo.splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                num = parts[1].strip().split()[0]
                if num.isdigit():
                    vals[parts[0].strip()] = int(num)
        ram_total_gb = round(vals.get("MemTotal", 0) / (1024 * 1024), 1)
        ram_avail_gb = round(vals.get("MemAvailable", 0) / (1024 * 1024), 1)
    except Exception:
        pass

    disk_total_gb = 0.0
    disk_free_gb = 0.0
    try:
        du = shutil.disk_usage("/")
        disk_total_gb = round(du.total / (1024**3), 1)
        disk_free_gb = round(du.free / (1024**3), 1)
    except Exception:
        pass

    hostname = socket.gethostname()
    arch = platform.machine()
    cpu_cores = os.cpu_count() or 1
    host_summary = (
        f"{hostname} ({arch} · {cpu_cores} vCPU · {ram_total_gb} GB RAM "
        f"[{ram_avail_gb} GB avail] · {disk_total_gb} GB Disk [{disk_free_gb} GB free])"
    )

    # Dynamically scan registered native tools so new tools auto-appear in self-inventory
    live_tools_by_domain: dict[str, list[str]] = {}
    total_native_tools = 0
    try:
        from tools.discovery import TOOL_DOMAIN_MAP
        from tools.schemas import FRIDAY_TOOL_SCHEMAS

        for schema in FRIDAY_TOOL_SCHEMAS:
            name = str((schema.get("function") or {}).get("name") or "").strip()
            if not name:
                continue
            dom = TOOL_DOMAIN_MAP.get(name, "operations")
            live_tools_by_domain.setdefault(dom, []).append(name)
            total_native_tools += 1
    except Exception:
        pass

    # Scan active persisted SQLite modules in workspace
    ws = Path(os.getenv("FRIDAY_WORKSPACE", str(Path.home() / ".openclaw" / "workspace")))
    mem_dir = ws / "memory"
    db_candidates = (
        "vault.db",
        "beam.db",
        "control_center.db",
        "automation_hub.db",
        "token_usage.db",
        "intel_brain.db",
        "aoi_learning.db",
        "personal_os.db",
        "second_brain.db",
        "vector_sync.db",
    )
    active_databases = [db for db in db_candidates if (mem_dir / db).exists()]

    return {
        "hostname": hostname,
        "architecture": arch,
        "os": f"{platform.system()} {platform.release()}",
        "python_version": platform.python_version(),
        "cpu_cores": cpu_cores,
        "ram_total_gb": ram_total_gb,
        "ram_available_gb": ram_avail_gb,
        "disk_total_gb": disk_total_gb,
        "disk_free_gb": disk_free_gb,
        "host_summary": host_summary,
        "native_tools_count": total_native_tools,
        "native_tools_by_domain": live_tools_by_domain,
        "active_databases": active_databases,
        "browser_enabled": os.getenv("AOI_BROWSER_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"},
        "vector_enabled": os.getenv("AOI_VECTOR_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"},
    }


def build_unified_capability_registry(
    *,
    vector_engine: Any = None,
    compute_mesh: Any = None,
    ops_engine: Any = None,
    intel_engine: Any = None,
    learning_engine: Any = None,
    google_workspace: Any = None,
    openclaw_bridge: Any = None,
    checked_at: str = "",
) -> dict[str, Any]:
    """Assemble the authoritative unified AOI capability registry + reconciliation report."""
    mesh_workers: list[dict[str, Any]] = []
    if compute_mesh is not None and hasattr(compute_mesh, "list_workers"):
        try:
            mesh_workers = list(compute_mesh.list_workers() or [])
        except Exception:
            mesh_workers = []
    online_workers = [w for w in mesh_workers if w.get("status") == "online"]

    qdrant_ok = bool(getattr(vector_engine, "_qdrant_ok", False)) if vector_engine is not None else False

    google_accounts: list[dict[str, Any]] = []
    if google_workspace is not None and hasattr(google_workspace, "list_accounts"):
        try:
            raw_acc = google_workspace.list_accounts()
            if isinstance(raw_acc, dict):
                raw_acc = raw_acc.get("accounts") or []
            if isinstance(raw_acc, list):
                google_accounts = [a for a in raw_acc if isinstance(a, dict)]
        except Exception:
            google_accounts = []

    capabilities: list[dict[str, Any]] = []
    for entry in ARCHITECTURAL_INTENT_CATALOG:
        item = dict(entry)
        cid = item["id"]
        if cid == "compute_mesh":
            item["state"] = "operational" if online_workers else "offline"
            item["available"] = bool(online_workers)
            item["runtime_note"] = (
                f"{len(online_workers)}/{len(mesh_workers)} local worker(s) online."
                if online_workers
                else f"0/{len(mesh_workers)} local worker(s) online (opportunistic only — VPS execution remains 100% operational)."
            )
            item["details"] = {"workers_total": len(mesh_workers), "workers_online": len(online_workers)}
        elif cid == "google_workspace":
            connected = [
                a for a in google_accounts
                if a.get("connected") or str(a.get("status") or "").lower() == "connected"
            ]
            item["state"] = "operational" if connected else ("configured" if google_accounts else "unverified")
            item["available"] = bool(connected)
            item["details"] = {"accounts_configured": len(google_accounts), "accounts_connected": len(connected)}
        elif cid == "kulon_campus_sync":
            item["state"] = "operational" if online_workers else "degraded"
            item["available"] = True  # Cached SnapshotStore remains readable even when local worker is offline
            item["runtime_note"] = (
                "Local worker online for live KULON sync."
                if online_workers
                else "Cached KULON snapshot readable; live sync resumes when Windows/Fedora worker is online."
            )
        else:
            item["state"] = "operational"
            item["available"] = True
        capabilities.append(item)

    if vector_engine is not None:
        capabilities.append(
            {
                "id": "hybrid_retrieval",
                "label": "Hybrid Vector + Rerank + FTS5",
                "category": "memory",
                "execution_environment": "vps_immediate",
                "authoritative_owner": "bridge/vector_engine.py + bridge/brain_notes.py",
                "purpose": "Combine Qdrant semantic recall, FlashRank reranking, and authoritative SQLite FTS5.",
                "state": "operational" if qdrant_ok else "degraded",
                "available": True,
                "fallback": "SQLite FTS5 remains authoritative when Qdrant is unavailable.",
                "details": {"qdrant": qdrant_ok},
            }
        )

    if ops_engine is not None:
        capabilities.append(
            {
                "id": "telegram_bridge",
                "label": "Telegram Two-Way Sync",
                "category": "comms",
                "execution_environment": "vps_immediate",
                "authoritative_owner": "bridge/ops_engine.py",
                "purpose": "Owner-verified Telegram notifications, document delivery, and mobile capture.",
                "state": "operational",
                "available": True,
            }
        )

    # Watchlist relevance audit (read-only, never auto-deletes user watches)
    watchlist_audit: dict[str, Any] = {"available": False, "watches": [], "summary": "Intel engine not attached."}
    if intel_engine is not None and hasattr(intel_engine, "audit_watchlists"):
        try:
            watchlist_audit = intel_engine.audit_watchlists()
        except Exception as exc:
            watchlist_audit = {"available": False, "error": str(exc), "watches": []}

    # Skill & learning telemetry (honest coverage reporting — never fabricates counts)
    skill_telemetry: dict[str, Any] = {"telemetry_coverage": "unavailable"}
    if learning_engine is not None:
        try:
            reflexions = learning_engine.list_reflexions(limit=20) if hasattr(learning_engine, "list_reflexions") else []
            gaps = learning_engine.list_knowledge_gaps(limit=20) if hasattr(learning_engine, "list_knowledge_gaps") else []
            contradictions = learning_engine.list_contradictions(status="open", limit=20) if hasattr(learning_engine, "list_contradictions") else []
            skill_telemetry = {
                "telemetry_coverage": "partial_persisted_records",
                "reflexions_count": len(reflexions),
                "open_knowledge_gaps": sum(1 for g in gaps if g.get("status") == "open"),
                "open_contradictions": len(contradictions),
            }
        except Exception:
            skill_telemetry = {"telemetry_coverage": "unavailable"}

    openclaw_status: dict[str, Any] = {"connected": False, "note": "OpenClaw bridge not attached."}
    if openclaw_bridge is not None and hasattr(openclaw_bridge, "get_status"):
        try:
            st = openclaw_bridge.get_status()
            openclaw_status = {
                "connected": bool(st.get("connected") or st.get("gateway_reachable")),
                "authorized_plugins": st.get("authorized_plugins_count", 0),
                "note": "Unconfigured OpenClaw plugins do NOT imply missing AOI capabilities; see openclaw_reconciliation.",
            }
        except Exception:
            openclaw_status = {"connected": False, "note": "OpenClaw status check unavailable."}

    self_profile = scan_live_runtime_self_profile()
    return {
        "ok": True,
        "checked_at": checked_at,
        "self_scan": self_profile,
        "execution_readiness": {
            "vps_immediate": {
                "status": "operational",
                "host": self_profile["host_summary"],
                "capabilities": [
                    "Friday Chat, Adaptive Style Mirroring & Simple/Auto/Thinking Modes",
                    "Dynamic Tool Orchestration & Grounded Web/Node Citations",
                    "Encrypted Credentials Vault (manage_vault — zero-leak + guarded owner reveal)",
                    "AOI Beam 2-Way AirDrop AOI <-> Telegram & Chat Attachment Beaming (manage_beam)",
                    "Token Usage Telemetry, WIB Active-Hours Scheduler & Live Pause/Resume (manage_aoi_control_and_hub)",
                    "Automation Hub: Beszel Multi-VPS Fleet Radar, Renewal Radar, Web Watchers & Direct 24/7 Kulon Batam",
                    "Web Search & On-Demand Playwright Browser",
                    "Native Document Extraction & OCR",
                    "Native Artifact Generation (PDF/DOCX/XLSX/PPTX)",
                    "Cognitive Memory, Second Brain & Continuous Intelligence",
                    "Google Workspace OAuth2 (when connected)",
                    "Durable Task Sessions & Intel Watchtower",
                ],
                "note": f"Runs independently on {self_profile['host_summary']} even when 0 local Compute Mesh workers are online.",
            },
            "opportunistic_local_mesh": {
                "status": "online" if online_workers else "offline",
                "workers_online": len(online_workers),
                "workers_total": len(mesh_workers),
                "requires_local_device": ["Local desktop/Fedora OS commands", "Local PocketDock SQLite sync"],
                "note": "Local PCs are opportunistic and never required to stay powered on; Kulon 24/7 probing runs directly from the Indonesia VPS.",
            },
        },
        "capabilities": capabilities,
        "openclaw_reconciliation": OPENCLAW_RECONCILIATION_MAP,
        "openclaw_status": openclaw_status,
        "watchlist_audit": watchlist_audit,
        "skill_telemetry": skill_telemetry,
    }


# ---------------------------------------------------------------------------
# Adaptive Typing-Style Mirroring, Response Modes & Grounded Source Attribution
# ---------------------------------------------------------------------------

_ID_CASUAL_MARKERS: frozenset[str] = frozenset(
    {
        "gw", "gue", "gua", "lu", "lo", "yg", "bgt", "banget", "gak", "ga", "ngga",
        "nggak", "dong", "nih", "sih", "jirs", "njir", "kocak", "udah", "udh",
        "wkwk", "bro", "cuy", "gass", "taro", "taruh", "masukin", "masukkin",
        "bikin", "bikinin", "gimana", "gmn", "kenapa", "knp", "biar", "kayak",
        "kaya", "misal", "trus", "trs", "aja", "doang", "kalo", "kalau", "mending",
    }
)
_ID_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "dan", "yang", "dari", "untuk", "dengan", "ini", "itu", "bisa", "tidak",
        "sudah", "belum", "akan", "atau", "juga", "saya", "anda", "tolong",
        "mohon", "bagaimana", "apakah", "berapa", "dimana", "kapan", "karena",
        "semua", "setiap", "seluruh", "pada", "dalam", "ke", "di", "ya", "yak",
        "buat", "cek", "cari", "simpan", "kirim", "rapihin", "rapikan",
    }
)
_EN_CASUAL_MARKERS: frozenset[str] = frozenset(
    {
        "bruh", "wdyt", "tbh", "ngl", "gonna", "wanna", "kinda", "sorta",
        "bro", "alr", "lol", "lmao", "wtf", "idk", "imo", "imho", "btw",
        "cuz", "tho", "yep", "nope", "aight", "pls", "plz",
    }
)
_EN_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "the", "and", "that", "this", "with", "from", "have", "what", "when",
        "where", "which", "would", "could", "should", "about", "there", "their",
        "make", "sure", "also", "just", "like", "need", "want", "please",
        "explain", "compare", "check", "give", "show", "build", "create",
        "how", "why", "can", "you", "your", "our", "into", "more", "some",
    }
)


def detect_user_style_profile(
    user_message: str,
    recent_user_messages: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministically detect Bleu's language (EN / ID / Mix) & tone (casual vs formal) with zero LLM cost."""
    current = (user_message or "").strip()
    # Weight the current message 2x, plus up to 2 recent user messages for stability on very short replies
    sample_parts = [current, current]
    if len(current.split()) <= 4 and recent_user_messages:
        sample_parts.extend(recent_user_messages[-2:])
    combined = " ".join(p for p in sample_parts if p).lower()
    tokens = re.findall(r"[a-z]{2,}", combined)
    tok_set = set(tokens)

    id_casual_hits = sum(1 for t in tokens if t in _ID_CASUAL_MARKERS)
    id_common_hits = sum(1 for t in tokens if t in _ID_COMMON_WORDS)
    en_casual_hits = sum(1 for t in tokens if t in _EN_CASUAL_MARKERS)
    en_common_hits = sum(1 for t in tokens if t in _EN_COMMON_WORDS)

    id_score = id_casual_hits * 1.6 + id_common_hits
    en_score = en_casual_hits * 1.4 + en_common_hits
    is_casual = (id_casual_hits > 0) or (en_casual_hits > 0) or bool(re.search(r"\b(u|ur)\b", combined))

    if id_score >= 2.0 and en_score >= 2.0:
        language_mode = "mix_id_en"
        style_rule = (
            "Bleu is writing in a natural Indonesian–English mix. Mirror that exact relaxed Indo–Eng developer mix "
            "naturally (e.g. Indonesian conversational flow with natural English technical terms), warm and personal "
            "without sounding forced or robotic."
        )
    elif id_score > en_score and id_score >= 1.5:
        if is_casual:
            language_mode = "id_casual"
            style_rule = (
                "Bleu is writing in casual Indonesian. Reply in natural, relaxed Indonesian matching Bleu's vibe "
                "(santai, langsung ke inti, akrab tapi tetap tajam & akurat — hindari bahasa buku yang kaku)."
            )
        else:
            language_mode = "id_formal"
            style_rule = (
                "Bleu is writing in clean/formal Indonesian. Reply in clear, polite, well-structured Indonesian."
            )
    elif en_score > id_score and en_score >= 1.5:
        if is_casual:
            language_mode = "en_casual"
            style_rule = (
                "Bleu is writing in casual English. Reply in sharp, relaxed, conversational developer English — "
                "natural and direct, no stiff corporate phrasing."
            )
        else:
            language_mode = "en_formal"
            style_rule = (
                "Bleu is writing in clear English. Reply in crisp, natural, well-structured English."
            )
    else:
        language_mode = "mix_id_en" if is_casual else "adaptive"
        style_rule = (
            "Match Bleu's exact language and register from the current message (English, Indonesian, or natural Indo–Eng mix)."
        )

    return {
        "language_mode": language_mode,
        "is_casual": is_casual,
        "id_score": round(id_score, 2),
        "en_score": round(en_score, 2),
        "style_rule": style_rule,
        "token_count": len(tok_set),
    }


def build_response_mode_and_citation_directive(
    response_mode: str,
    style_profile: dict[str, Any],
    recall_meta: dict[str, Any] | None = None,
) -> str:
    """Build compact prompt instructions for style mirroring, Simple/Thinking depth, and grounded citations."""
    mode = (response_mode or "auto").strip().lower()
    if mode not in {"simple", "auto", "thinking"}:
        mode = "auto"

    if mode == "simple":
        mode_block = (
            "[RESPONSE MODE: SIMPLE / FAST]\n"
            "- Give a crisp, direct, easy-to-scan answer (1–2 short paragraphs or tight bullet points).\n"
            "- Skip long preambles or unnecessary tangents; get straight to the actionable answer."
        )
    elif mode == "thinking":
        mode_block = (
            "[RESPONSE MODE: COMPLEX / DEEP THINKING]\n"
            "- Do the full analytical heavy lifting. Do NOT give a shallow 2-sentence reply.\n"
            "- Break down the problem thoroughly across multiple well-structured paragraphs/sections: root causes, "
            "architecture/mechanics, tradeoffs, edge cases, concrete examples or commands, and a clear recommendation.\n"
            "- When facts depend on current info or AOI data, actively cross-check tools (web search/browse, Intel nodes, "
            "Second Brain, Vault/Beam/Control Hub) before synthesizing."
        )
    else:
        mode_block = (
            "[RESPONSE MODE: AUTO (ADAPTIVE)]\n"
            "- Scale depth naturally to the question: quick & snappy for simple asks, structured & thorough for complex ones."
        )

    injected_nodes = (recall_meta or {}).get("injected_intel_nodes") or []
    node_hints = ""
    if injected_nodes:
        titles = [str(n.get("title") or n.get("id") or "").strip() for n in injected_nodes[:6] if isinstance(n, dict)]
        titles = [t for t in titles if t]
        if titles:
            node_hints = f"\n- Active AOI Knowledge Nodes in context this turn: {', '.join(titles)}."

    citation_block = (
        "[GROUNDED SOURCES & PROVENANCE]\n"
        "- Whenever you use information from web tools OR AOI's internal knowledge (Intel Nodes, Second Brain, Vault, Beam, "
        "Beszel Fleet, Token Ledger, Kulon), ALWAYS cite your actual sources clearly.\n"
        "- End substantive/research/knowledge answers with a compact **Sources** section distinguishing:\n"
        "  - 🌐 **Web**: clickable markdown links `[Page Title](https://...)` for exact URLs returned by tools.\n"
        "  - 🧠 **AOI Knowledge**: exact Intel Node title, Second Brain note title, or AOI module name.\n"
        "- NEVER fabricate URLs, domains, or node titles that were not present in tool results or context."
        f"{node_hints}"
    )

    style_block = (
        f"[PERSONAL STYLE MIRRORING — {style_profile.get('language_mode', 'adaptive')}]\n"
        f"- {style_profile.get('style_rule', '')}\n"
        "- Address the user as Bleu naturally when appropriate; be personal, sharp, and genuine."
    )

    return f"\n\n{style_block}\n\n{mode_block}\n\n{citation_block}"


