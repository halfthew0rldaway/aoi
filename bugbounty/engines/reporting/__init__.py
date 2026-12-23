"""Reporting Engine — builds redacted, submission-ready drafts (never auto-submits)."""

from __future__ import annotations

from typing import Any

from bugbounty.core.models import EvidenceItem, Finding, Program, new_id, utc_now_iso
from bugbounty.core.redaction import redact_text
from bugbounty.core.store import BugBountyStore


class ReportingEngine:
    def __init__(self, store: BugBountyStore) -> None:
        self.store = store

    def generate_draft(
        self,
        *,
        program: Program,
        finding: Finding,
        evidence: list[EvidenceItem],
    ) -> dict[str, Any]:
        steps_md = "\n".join(f"{i}. {redact_text(s)}" for i, s in enumerate(finding.repro_steps, start=1)) or "1. _Add verified reproduction steps._"
        evidence_md = "\n\n".join(
            f"### {ev.label} (`{ev.kind}`, SHA-256: `{ev.sha256[:16]}...`)\n```\n{ev.content_redacted}\n```"
            for ev in evidence
        ) or "_Attach minimal redacted PoC evidence._"

        proven = finding.proven_impact or finding.impact or "_Describe demonstrated impact only._"
        theoretical = finding.theoretical_impact or "_Optional: separate theoretical risk from proven impact._"
        body = redact_text(
            f"""# {finding.title}

- **Program:** {program.name} (`{program.platform}:{program.handle}`)
- **Asset:** `{finding.asset}`
- **Vulnerability Class:** `{finding.vuln_class}`
- **Severity:** `{finding.severity.upper()}` (Confidence: `{finding.confidence}`)
- **Status:** `DRAFT — REQUIRES HUMAN REVIEW BEFORE SUBMISSION`

## Summary
{finding.summary or "_Summarize root cause and impact in 2-3 sentences._"}

## Prerequisites
{finding.prerequisites or "_Test accounts, roles, or environment notes._"}

## Expected vs. Actual Behavior
- **Expected:** {finding.expected_behavior or "_Describe secure expected behavior._"}
- **Actual:** {finding.actual_behavior or "_Describe observed vulnerable behavior._"}

## Steps to Reproduce
{steps_md}

## Evidence (Redacted)
{evidence_md}

## Proven Impact
{proven}

## Theoretical Risk (Not Yet Demonstrated)
{theoretical}

## Remediation
{finding.remediation or "_Describe root-cause server-side fix._"}
"""
        )

        report_id = new_id("rpt")
        now = utc_now_iso()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO reports (
                    id, finding_id, program_id, title, platform, severity,
                    status, markdown_body, redaction_verified, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, 1, ?, ?)
                """,
                (report_id, finding.id, program.id, finding.title, program.platform, finding.severity, body, now, now),
            )
            conn.commit()
        return {
            "id": report_id,
            "finding_id": finding.id,
            "program_id": program.id,
            "title": finding.title,
            "platform": program.platform,
            "severity": finding.severity,
            "status": "draft",
            "markdown_body": body,
            "redaction_verified": True,
            "created_at": now,
        }

    def update_report(
        self,
        *,
        report_id: str,
        markdown_body: str | None = None,
        status: str | None = None,
        manual_confirmation: bool = False,
    ) -> dict[str, Any] | None:
        allowed = {"draft", "in_review", "report_ready", "submitted", "closed"}
        if status is not None:
            st = status.strip().lower()
            if st not in allowed:
                raise ValueError(f"Invalid report status: {status}")
            if st == "submitted" and not manual_confirmation:
                raise ValueError("Marking a report as 'submitted' requires explicit manual_confirmation=True.")
        else:
            st = None

        now = utc_now_iso()
        with self.store.connect() as conn:
            cur = conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
            if not cur:
                return None
            new_body = redact_text(markdown_body) if markdown_body is not None else cur["markdown_body"]
            new_status = st or cur["status"]
            conn.execute(
                "UPDATE reports SET markdown_body=?, status=?, redaction_verified=1, updated_at=? WHERE id=?",
                (new_body, new_status, now, report_id),
            )
            conn.commit()
            r = conn.execute("SELECT * FROM reports WHERE id=?", (report_id,)).fetchone()
        return {
            "id": r["id"],
            "finding_id": r["finding_id"],
            "program_id": r["program_id"],
            "title": r["title"],
            "platform": r["platform"],
            "severity": r["severity"],
            "status": r["status"],
            "markdown_body": r["markdown_body"],
            "redaction_verified": bool(r["redaction_verified"]),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_reports(self, program_id: str = "") -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            if program_id:
                rows = conn.execute("SELECT * FROM reports WHERE program_id=? ORDER BY updated_at DESC", (program_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM reports ORDER BY updated_at DESC").fetchall()
        return [
            {
                "id": r["id"],
                "finding_id": r["finding_id"],
                "program_id": r["program_id"],
                "title": r["title"],
                "platform": r["platform"],
                "severity": r["severity"],
                "status": r["status"],
                "markdown_body": r["markdown_body"],
                "redaction_verified": bool(r["redaction_verified"]),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
