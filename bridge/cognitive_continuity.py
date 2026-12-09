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
            r"\b(lanjut\s+(yang\s+)?(kemarin|tadi|sebelumnya)|continue\s+(from\s+)?(yesterday|last\s+time|where\s+we\s+left)|sampai\s+mana\s+(tadi|kemarin)|balik\s+ke\s+topik)\b",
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
