"""PolicyEngine — deterministic policy parsing, ambiguity detection, and versioning."""

from __future__ import annotations

import hashlib
import re
from typing import Any

from bugbounty.core.models import PolicySnapshot, new_id

FORBIDDEN_OPERATIONS = frozenset(
    {
        "dos",
        "ddos",
        "brute_force",
        "credential_stuffing",
        "phishing",
        "social_engineering",
        "physical_attack",
        "destructive_mutation",
        "bulk_exfiltration",
        "malware",
        "autonomous_submission",
    }
)

_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:req(?:uests)?|rps)(?:\s*(?:/|per)\s*(?:s|sec|second))?", re.IGNORECASE)
_HEADER_RE = re.compile(r"\b(X-[A-Za-z0-9-]+)\s*:\s*([^\s,;]+)", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"(?:\*\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE)

_EXCLUSION_KEYWORDS = (
    "missing security headers",
    "self-xss",
    "logout csrf",
    "clickjacking",
    "rate limiting",
    "denial of service",
    "dos",
    "social engineering",
    "phishing",
    "spf",
    "dmarc",
    "dkim",
    "automated scanner",
    "brute force",
)


class PolicyEngine:
    """Extracts structured constraints from raw policy text and tracks version hashes."""

    def parse_policy(
        self,
        *,
        program_id: str,
        raw_policy: str,
        source_url: str = "",
        previous_hash: str = "",
    ) -> tuple[PolicySnapshot, bool]:
        text = (raw_policy or "").strip()
        lower = text.lower()
        version_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

        ambiguities: list[str] = []
        if not text:
            ambiguities.append("Policy text is empty — manual review required.")

        # Rate limit extraction
        rate_match = _RATE_RE.search(text)
        extracted_rps: float | None = float(rate_match.group(1)) if rate_match else None
        if extracted_rps is None:
            ambiguities.append("No explicit rate limit found; defaulting conservatively to 2 req/sec.")

        # Required headers extraction
        required_headers = {m.group(1): m.group(2).rstrip(".,;)") for m in _HEADER_RE.finditer(text)}

        # Automation / AI policy extraction
        if any(k in lower for k in ("no automated", "prohibit automated", "manual testing only", "automated scanning is prohibited")):
            automation_policy = "restricted"
        elif any(k in lower for k in ("hacker-in-the-loop", "human in the loop", "human verification")):
            automation_policy = "human_in_loop"
        elif any(k in lower for k in ("no ai", "ai prohibited", "ai-generated reports are not allowed")):
            automation_policy = "prohibited"
        else:
            automation_policy = "passive_only"
            if "automat" not in lower:
                ambiguities.append("Automation/AI policy not explicitly stated; defaulting to passive_only.")

        safe_harbor = "safe harbor" in lower
        if not safe_harbor:
            ambiguities.append("Safe Harbor clause not detected — verify legal protection manually.")

        exclusions = [kw for kw in _EXCLUSION_KEYWORDS if kw in lower]
        mentioned_domains = sorted(set(m.group(0).lower() for m in _DOMAIN_RE.finditer(text)))[:40]

        parsed: dict[str, Any] = {
            "rate_limit_rps": min(extracted_rps, 5.0) if extracted_rps is not None else 2.0,
            "raw_extracted_rps": extracted_rps,
            "required_headers": required_headers,
            "automation_policy": automation_policy,
            "safe_harbor": safe_harbor,
            "exclusions": exclusions,
            "mentioned_domains": mentioned_domains,
            "requires_manual_review": bool(ambiguities),
        }

        snapshot = PolicySnapshot(
            id=new_id("pol"),
            program_id=program_id,
            version_hash=version_hash,
            raw_policy=text,
            parsed=parsed,
            ambiguities=ambiguities,
            source_url=source_url,
        )
        changed = bool(previous_hash and previous_hash != version_hash)
        return snapshot, changed
