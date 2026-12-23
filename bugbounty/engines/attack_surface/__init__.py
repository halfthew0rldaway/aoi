"""Attack Surface Analysis Engine — classifies endpoints, auth flows, and priority surfaces."""

from __future__ import annotations

import re
from typing import Any

_CATEGORIES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("auth_flow", re.compile(r"/(?:login|logout|signin|signup|register|oauth|token|password|reset|2fa|mfa)", re.I), "Authentication / ATO"),
    ("object_identifier", re.compile(r"/(?:\{[^}]+\}|[0-9]+|[0-9a-f]{8}-[0-9a-f-]{27})(?=/|$|\?)", re.I), "BOLA / IDOR"),
    ("admin_privilege", re.compile(r"/(?:admin|internal|manage|roles?|permissions?|orgs?|teams?|invites?)", re.I), "Broken Access Control"),
    ("file_upload", re.compile(r"/(?:upload|avatar|attachment|import|export|download|pdf|files?)", re.I), "File Upload / Path Traversal"),
    ("server_fetch", re.compile(r"/(?:webhook|fetch|proxy|preview|rss|callback|url)", re.I), "SSRF"),
    ("api_surface", re.compile(r"/(?:api|v[0-9]+|graphql|rest|rpc)", re.I), "API Authorization"),
    ("commerce_logic", re.compile(r"/(?:checkout|cart|coupon|promo|billing|pay|invoice|refund|wallet|credits?)", re.I), "Business Logic / Race Condition"),
)


class AttackSurfaceAnalyzer:
    def analyze_endpoints(self, endpoints: list[str]) -> dict[str, Any]:
        classified: list[dict[str, Any]] = []
        summary: dict[str, int] = {}

        for ep in endpoints:
            clean = (ep or "").strip()
            if not clean:
                continue
            tags: list[str] = []
            hypotheses: list[str] = []
            for tag, pattern, hyp in _CATEGORIES:
                if pattern.search(clean):
                    tags.append(tag)
                    hypotheses.append(hyp)
                    summary[tag] = summary.get(tag, 0) + 1
            priority = "high" if any(t in tags for t in ("auth_flow", "admin_privilege", "object_identifier", "server_fetch", "commerce_logic")) else (
                "medium" if tags else "low"
            )
            classified.append(
                {
                    "endpoint": clean,
                    "categories": tags or ["general"],
                    "hypotheses": sorted(set(hypotheses)) or ["General input & config review"],
                    "priority": priority,
                }
            )

        return {
            "total": len(classified),
            "summary": summary,
            "endpoints": classified,
        }
