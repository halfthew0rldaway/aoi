"""Core typed models for the isolated Bug Bounty Research Engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
import uuid


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class AuthorizationRecord:
    program_id: str
    authorized: bool
    active_testing_approved: bool = False
    approved_by: str = ""
    approved_at: str = ""
    expires_at: str = ""
    allowed_methods: list[str] = field(default_factory=lambda: ["GET", "HEAD", "OPTIONS"])
    max_requests_per_second: float = 2.0
    required_headers: dict[str, str] = field(default_factory=dict)
    stop_conditions: list[str] = field(
        default_factory=lambda: [
            "consecutive_errors>=5",
            "http_429_burst>=3",
            "scope_violation",
            "sensitive_data_detected",
        ]
    )
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PolicyDecision:
    allowed: bool
    reason: str
    risk_level: str = "low"
    requires_human_approval: bool = False
    checks: dict[str, bool] = field(default_factory=dict)
    matched_rule: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Program:
    id: str
    platform: str
    handle: str
    name: str
    url: str = ""
    program_type: str = "vdp"  # vdp | public_bbp | private_bbp | local_lab
    safe_harbor: bool = False
    reward_min: int = 0
    reward_max: int = 0
    currency: str = "USD"
    eligibility: str = "open"
    in_scope: list[str] = field(default_factory=list)
    out_of_scope: list[str] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)
    automation_policy: str = "passive_only"  # passive_only | human_in_loop | restricted | prohibited
    rate_limit_rps: float = 2.0
    disclosure_policy: str = "coordinated_only"
    source_url: str = ""
    status: str = "review_required"  # review_required | authorized | paused | archived
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PolicySnapshot:
    id: str
    program_id: str
    version_hash: str
    raw_policy: str
    parsed: dict[str, Any]
    ambiguities: list[str] = field(default_factory=list)
    source_url: str = ""
    captured_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Asset:
    id: str
    program_id: str
    value: str
    asset_type: str = "web"  # web | api | wildcard | mobile | local_lab
    in_scope: bool = False
    technologies: list[str] = field(default_factory=list)
    endpoints: list[str] = field(default_factory=list)
    classification: dict[str, Any] = field(default_factory=dict)
    source: str = "manual"
    discovered_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Finding:
    id: str
    program_id: str
    asset: str
    title: str
    vuln_class: str
    severity: str = "medium"  # info | low | medium | high | critical
    status: str = "candidate"
    confidence: str = "low"  # low | medium | high
    fingerprint: str = ""
    summary: str = ""
    expected_behavior: str = ""
    actual_behavior: str = ""
    repro_steps: list[str] = field(default_factory=list)
    impact: str = ""
    proven_impact: str = ""
    theoretical_impact: str = ""
    prerequisites: str = ""
    reviewer_notes: str = ""
    session_id: str = ""
    remediation: str = ""
    source_engine: str = "manual"
    lesson_id: str = ""
    reward_amount: int = 0
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvidenceItem:
    id: str
    finding_id: str
    program_id: str
    kind: str  # screenshot | http_artifact | http_trace | video | note | curl_poc | impact_note
    label: str
    content_redacted: str
    sha256: str
    session_id: str = ""
    target: str = ""
    description: str = ""
    mime_type: str = "text/plain"
    file_size: int = 0
    storage_relpath: str = ""
    deleted_at: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
