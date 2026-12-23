"""BugBountyEngine — unified isolated orchestrator & Friday integration facade."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bugbounty import is_module_enabled
from bugbounty.core.authorization import AuthorizationGuard
from bugbounty.core.models import new_id, utc_now_iso
from bugbounty.core.policy_engine import PolicyEngine
from bugbounty.core.redaction import redact_value
from bugbounty.core.scope_enforcer import ScopeEnforcer
from bugbounty.core.store import BugBountyStore
from bugbounty.engines.attack_surface import AttackSurfaceAnalyzer
from bugbounty.engines.controlled_scanning import ControlledScanner
from bugbounty.engines.passive_recon import PassiveReconEngine
from bugbounty.engines.program_intelligence import PLATFORM_REFERENCES, ProgramIntelligenceEngine
from bugbounty.engines.reporting import ReportingEngine
from bugbounty.engines.validation import ValidationEngine
from bugbounty.engines.vulnerability_analysis import VulnerabilityAnalyzer
from bugbounty.knowledge import LearningEngine

CAPABILITY_REGISTRY: list[dict[str, Any]] = [
    {"id": "bb.programs.list", "tier": "read", "requires_active_approval": False, "description": "List programs and reward metadata."},
    {"id": "bb.policy.snapshot", "tier": "write_isolated", "requires_active_approval": False, "description": "Parse and version a program policy snapshot."},
    {"id": "bb.scope.check", "tier": "read", "requires_active_approval": False, "description": "Deterministically evaluate target scope and exclusions."},
    {"id": "bb.recon.passive", "tier": "write_isolated", "requires_active_approval": False, "description": "Register authorized passive assets and technologies."},
    {"id": "bb.surface.analyze", "tier": "read", "requires_active_approval": False, "description": "Classify endpoints and suggest safe hypotheses."},
    {"id": "bb.scan.controlled", "tier": "active_gated", "requires_active_approval": True, "description": "Run policy-gated, rate-limited controlled checks."},
    {"id": "bb.findings.manage", "tier": "write_isolated", "requires_active_approval": False, "description": "Record, deduplicate, and validate candidate findings."},
    {"id": "bb.evidence.add", "tier": "write_isolated", "requires_active_approval": False, "description": "Store redacted evidence with SHA-256 integrity hash."},
    {"id": "bb.reports.draft", "tier": "write_isolated", "requires_active_approval": False, "description": "Generate redacted submission draft (never auto-submits)."},
    {"id": "bb.learning.progress", "tier": "write_isolated", "requires_active_approval": False, "description": "Track human researcher learning progress."},
]


class BugBountyEngine:
    """Self-contained subsystem; disabling it never affects unrelated Friday/AOI modules."""

    def __init__(self, workspace_dir: Path | str, seed_local_lab: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.store = BugBountyStore(self.workspace_dir)
        self.scope_enforcer = ScopeEnforcer()
        self.policy_engine = PolicyEngine()
        self.auth_guard = AuthorizationGuard(self.store, self.scope_enforcer)
        self.programs = ProgramIntelligenceEngine(self.store, self.policy_engine)
        self.passive_recon = PassiveReconEngine(self.store, self.scope_enforcer)
        self.attack_surface = AttackSurfaceAnalyzer()
        self.vuln_analysis = VulnerabilityAnalyzer()
        self.scanner = ControlledScanner(self.store, self.auth_guard)
        self.validation = ValidationEngine(self.store)
        self.reporting = ReportingEngine(self.store)
        self.learning = LearningEngine(self.store)
        self._seeded = False
        self._seed_local_lab = seed_local_lab

    def _ensure_ready(self) -> None:
        self.store.ensure_init()
        if self._seed_local_lab and not self._seeded:
            self.programs.seed_local_lab_if_empty()
            self._seeded = True

    def get_overview(self) -> dict[str, Any]:
        self._ensure_ready()
        programs = self.programs.list_programs()
        findings = self.validation.list_findings()
        reports = self.reporting.list_reports()
        lessons = self.learning.list_lessons_with_progress()
        runs = self.scanner.list_runs(limit=20)
        sessions = self.list_sessions(limit=20)
        evidence_count = len(self.validation.list_evidence())

        total_rewards = sum(f.reward_amount for f in findings)
        by_status: dict[str, int] = {}
        for f in findings:
            by_status[f.status] = by_status.get(f.status, 0) + 1

        return {
            "enabled": is_module_enabled(),
            "isolated_db_path": str(self.store.db_path),
            "counts": {
                "programs": len(programs),
                "authorized_programs": sum(1 for p in programs if p.status == "authorized"),
                "findings_total": len(findings),
                "findings_candidate": by_status.get("candidate", 0),
                "findings_validated": by_status.get("validated", 0),
                "findings_false_positive": by_status.get("false_positive", 0),
                "evidence_items": evidence_count,
                "report_drafts": len(reports),
                "scan_runs": len(runs),
                "sessions": len(sessions),
                "lessons_completed": sum(1 for l in lessons if l["status"] == "completed"),
                "lessons_total": len(lessons),
            },
            "rewards_total_usd": total_rewards,
            "platforms": PLATFORM_REFERENCES,
            "capabilities": CAPABILITY_REGISTRY,
            "recent_audit": self.store.list_audit(limit=15),
        }

    def check_scope(self, program_id: str, target: str) -> dict[str, Any]:
        self._ensure_ready()
        program = self.programs.get_program(program_id)
        if not program:
            return {"allowed": False, "reason": f"Program '{program_id}' not found (fail-closed)."}
        decision = self.scope_enforcer.check_target(
            target=target,
            in_scope=program.in_scope,
            out_of_scope=program.out_of_scope,
            is_local_lab=(program.program_type == "local_lab"),
        )
        self.store.log_audit(
            program_id=program_id,
            action="scope_check",
            target=target,
            actor="owner",
            allowed=decision.allowed,
            reason=decision.reason,
        )
        return decision.to_dict()

    def create_session(self, *, program_id: str, title: str, stage: str = "discovery") -> dict[str, Any]:
        self._ensure_ready()
        sid = new_id("bbs")
        now = utc_now_iso()
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO research_sessions (id, program_id, title, stage, status, summary, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', '', ?, ?)
                """,
                (sid, program_id, title.strip(), stage.strip().lower(), now, now),
            )
            conn.commit()
        return {"id": sid, "program_id": program_id, "title": title.strip(), "stage": stage, "status": "active", "created_at": now}

    def list_sessions(self, program_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        self._ensure_ready()
        capped = max(1, min(int(limit), 200))
        with self.store.connect() as conn:
            if program_id:
                rows = conn.execute(
                    "SELECT * FROM research_sessions WHERE program_id=? ORDER BY updated_at DESC LIMIT ?",
                    (program_id, capped),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM research_sessions ORDER BY updated_at DESC LIMIT ?",
                    (capped,),
                ).fetchall()
        return [dict(r) for r in rows]

    def enqueue_job(
        self,
        *,
        program_id: str,
        job_type: str,
        idempotency_key: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotent persistent job enqueue (prevents duplicate jobs across restarts)."""
        import json as _json

        self._ensure_ready()
        key = idempotency_key.strip()
        now = utc_now_iso()
        with self.store.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM research_jobs WHERE idempotency_key=?",
                (key,),
            ).fetchone()
            if existing:
                row = dict(existing)
                row["payload"] = _json.loads(row.pop("payload_json") or "{}")
                row["result"] = _json.loads(row.pop("result_json") or "{}")
                return row, True
            jid = new_id("job")
            conn.execute(
                """
                INSERT INTO research_jobs (
                    id, program_id, job_type, idempotency_key, status,
                    attempts, max_attempts, payload_json, result_json, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'queued', 0, 3, ?, '{}', '', ?, ?)
                """,
                (jid, program_id, job_type.strip().lower(), key, _json.dumps(redact_value(payload or {})), now, now),
            )
            conn.commit()
            created = dict(conn.execute("SELECT * FROM research_jobs WHERE id=?", (jid,)).fetchone())
        created["payload"] = _json.loads(created.pop("payload_json") or "{}")
        created["result"] = _json.loads(created.pop("result_json") or "{}")
        return created, False

    def list_jobs(self, program_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        import json as _json

        self._ensure_ready()
        capped = max(1, min(int(limit), 200))
        with self.store.connect() as conn:
            if program_id:
                rows = conn.execute(
                    "SELECT * FROM research_jobs WHERE program_id=? ORDER BY updated_at DESC LIMIT ?",
                    (program_id, capped),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM research_jobs ORDER BY updated_at DESC LIMIT ?",
                    (capped,),
                ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            item["payload"] = _json.loads(item.pop("payload_json") or "{}")
            item["result"] = _json.loads(item.pop("result_json") or "{}")
            out.append(item)
        return out

    def build_friday_summary(self, max_items: int = 5) -> dict[str, Any]:
        """Returns redacted, bounded summary safe to pass to Friday's conversational layer.

        Never injects raw private evidence or secrets into ordinary AOI memory.
        """
        ov = self.get_overview()
        findings = self.validation.list_findings()[:max_items]
        return redact_value(
            {
                "module": "bugbounty",
                "enabled": ov["enabled"],
                "counts": ov["counts"],
                "rewards_total_usd": ov["rewards_total_usd"],
                "recent_findings": [
                    {
                        "id": f.id,
                        "title": f.title,
                        "vuln_class": f.vuln_class,
                        "severity": f.severity,
                        "status": f.status,
                        "lesson_id": f.lesson_id,
                    }
                    for f in findings
                ],
                "isolation_notice": "Raw evidence and credentials stay isolated inside bugbounty.db.",
            }
        )
