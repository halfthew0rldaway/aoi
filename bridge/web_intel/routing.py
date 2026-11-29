"""Unified Intelligence Router and multi-variant search query planner."""

from __future__ import annotations

import re
from typing import Any

from web_intel.security import sanitize_search_query

# ── 3. Unified Intelligence Router & Query Planner ───────────────────────────


def route_research_mode(
    user_message: str,
    *,
    internal_hits: int = 0,
    explicit_mode: str | None = None,
) -> dict[str, Any]:
    """Select optimal research depth: instant | contextual | quick_search | browsing | deep_research."""
    allowed = {"instant", "contextual", "quick_search", "browsing", "deep_research"}
    if explicit_mode and explicit_mode.lower() in allowed:
        return {"mode": explicit_mode.lower(), "reason": "explicit_user_request"}

    msg = (user_message or "").strip()
    low = msg.lower()
    if len(msg) < 12 and not re.search(r"https?://", low):
        return {"mode": "instant", "reason": "short_conversational_turn"}
    if re.search(r"https?://\S+", msg):
        return {"mode": "browsing", "reason": "explicit_url_provided"}
    if any(
        w in low
        for w in (
            "deep research",
            "riset mendalam",
            "bandingkan mendalam",
            "compare thoroughly",
            "investigasi",
            "dossier",
            "literature review",
            "survey paper",
            "comprehensive comparison",
        )
    ):
        return {"mode": "deep_research", "reason": "deep_investigation_requested"}
    if any(
        w in low
        for w in (
            "terbaru",
            "latest",
            "hari ini",
            "today",
            "2026",
            "harga",
            "price",
            "rilis",
            "release",
            "berita",
            "news",
            "cve",
            "security advisory",
            "cari di internet",
            "search web",
        )
    ):
        return {"mode": "quick_search", "reason": "time_sensitive_or_external_verification"}
    if internal_hits >= 2:
        return {"mode": "contextual", "reason": "sufficient_internal_knowledge"}
    return {"mode": "instant", "reason": "stable_general_turn"}


def plan_search_queries(
    topic: str,
    *,
    category: str = "general",
    max_queries: int = 3,
) -> list[dict[str, str]]:
    """Generate clean, deduplicated, privacy-safe search queries with locale variants."""
    clean, _ = sanitize_search_query(topic)
    if not clean:
        return []
    low = clean.lower()
    is_id = any(w in low for w in ("indonesia", "jakarta", "harga", "terbaru", "bagaimana", "perbandingan", "kuliah", "undira"))
    queries: list[dict[str, str]] = [{"query": clean, "locale": "id" if is_id else "en", "purpose": "primary"}]

    if max_queries >= 2:
        if category == "academic" or any(w in low for w in ("paper", "benchmark", "algorithm", "rag", "llm")):
            queries.append({"query": f"{clean} benchmark OR paper 2025 2026", "locale": "en", "purpose": "academic_evidence"})
        elif category == "docs" or any(w in low for w in ("api", "error", "config", "install", "library", "framework")):
            queries.append({"query": f"{clean} official documentation release notes", "locale": "en", "purpose": "official_docs"})
        elif is_id:
            queries.append({"query": f"{clean} terbaru 2026", "locale": "id", "purpose": "fresh_local"})
        else:
            queries.append({"query": f"{clean} official comparison review 2026", "locale": "en", "purpose": "corroboration"})

    if max_queries >= 3:
        queries.append({"query": f"{clean} limitations OR issues OR critique", "locale": "en", "purpose": "contradiction_check"})

    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for item in queries:
        k = item["query"].lower()
        if k not in seen:
            seen.add(k)
            out.append(item)
    return out[:max_queries]


