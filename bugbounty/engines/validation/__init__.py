"""Validation & Evidence Manager — lifecycle, deduplication, safe uploads, integrity & quality gates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from bugbounty.core.models import EvidenceItem, Finding, new_id, utc_now_iso
from bugbounty.core.redaction import redact_text, redact_value
from bugbounty.core.store import BugBountyStore
from bugbounty.engines.vulnerability_analysis import VULN_CHECKLIST_CATALOG

ALLOWED_STATUSES = frozenset(
    {
        "candidate",
        "needs_review",
        "validating",
        "validated",
        "false_positive",
        "rejected",
        "duplicate",
        "report_ready",
        "submitted",
        "triaged",
        "resolved",
        "closed",
    }
)

MAX_IMAGE_BYTES = 5 * 1024 * 1024   # 5 MiB
MAX_VIDEO_BYTES = 25 * 1024 * 1024  # 25 MiB

# Magic-byte signatures — never trust client extension or Content-Type header alone
_UPLOAD_SIGNATURES: dict[str, tuple[str, str, int]] = {
    "image/png": (".png", "screenshot", MAX_IMAGE_BYTES),
    "image/jpeg": (".jpg", "screenshot", MAX_IMAGE_BYTES),
    "image/webp": (".webp", "screenshot", MAX_IMAGE_BYTES),
    "video/webm": (".webm", "video", MAX_VIDEO_BYTES),
    "video/mp4": (".mp4", "video", MAX_VIDEO_BYTES),
}


def detect_allowed_mime(data: bytes) -> str | None:
    if len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if data[4:8] == b"ftyp":
        return "video/mp4"
    return None


def finding_fingerprint(program_id: str, asset: str, vuln_class: str, title: str) -> str:
    raw = f"{program_id}|{asset.strip().lower()}|{vuln_class.strip().lower()}|{title.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _normalize_ev_kind(kind: str) -> str:
    k = (kind or "").strip().lower()
    if k in {"http_trace", "http_artifact", "curl_poc"}:
        return "http"
    if k in {"screenshot", "image"}:
        return "screenshot"
    if k == "video":
        return "video"
    return k or "note"


class ValidationEngine:
    def __init__(self, store: BugBountyStore) -> None:
        self.store = store

    def record_finding(
        self,
        *,
        program_id: str,
        asset: str,
        title: str,
        vuln_class: str,
        severity: str = "medium",
        summary: str = "",
        expected_behavior: str = "",
        actual_behavior: str = "",
        repro_steps: list[str] | None = None,
        impact: str = "",
        proven_impact: str = "",
        theoretical_impact: str = "",
        prerequisites: str = "",
        reviewer_notes: str = "",
        session_id: str = "",
        remediation: str = "",
        source_engine: str = "manual",
    ) -> tuple[Finding, bool]:
        fp = finding_fingerprint(program_id, asset, vuln_class, title)
        lesson_id = VULN_CHECKLIST_CATALOG.get(vuln_class.lower(), {}).get("lesson_id", "access-control-fundamentals")
        now = utc_now_iso()

        with self.store.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM findings WHERE program_id=? AND fingerprint=?",
                (program_id, fp),
            ).fetchone()
            if existing:
                return self._row_to_finding(existing), True

            fid = new_id("fnd")
            conn.execute(
                """
                INSERT INTO findings (
                    id, program_id, asset, title, vuln_class, severity, status, confidence,
                    fingerprint, summary, expected_behavior, actual_behavior, repro_steps_json,
                    impact, proven_impact, theoretical_impact, prerequisites, reviewer_notes,
                    session_id, remediation, source_engine, lesson_id, reward_amount, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'candidate', 'low', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    fid, program_id, asset.strip(), title.strip(), vuln_class.strip().lower(),
                    severity.strip().lower(), fp, redact_text(summary),
                    redact_text(expected_behavior), redact_text(actual_behavior),
                    json.dumps([redact_text(s) for s in (repro_steps or [])]),
                    redact_text(impact), redact_text(proven_impact), redact_text(theoretical_impact),
                    redact_text(prerequisites), redact_text(reviewer_notes), session_id.strip(),
                    redact_text(remediation), source_engine, lesson_id, now, now,
                ),
            )
            conn.execute(
                """
                INSERT INTO finding_status_history (finding_id, from_status, to_status, confidence, actor, note, created_at)
                VALUES (?, '', 'candidate', 'low', ?, 'Initial candidate recorded', ?)
                """,
                (fid, source_engine, now),
            )
            conn.commit()
        return self.get_finding(fid), False  # type: ignore[return-value]

    def evaluate_evidence_gate(
        self,
        *,
        finding: Finding,
        evidence: list[EvidenceItem],
        program_authorized: bool = True,
    ) -> dict[str, Any]:
        active_ev = [e for e in evidence if not e.deleted_at]
        present_kinds = {_normalize_ev_kind(e.kind) for e in active_ev}
        vc = finding.vuln_class.lower()

        missing: list[dict[str, str]] = []
        required: list[str] = ["reproduction_steps", "impact_explanation", "scope_confirmation"]

        if not program_authorized:
            missing.append({
                "requirement": "scope_confirmation",
                "reason": "Program authorization is missing or inactive; cannot prepare report.",
            })

        if not finding.repro_steps:
            missing.append({
                "requirement": "reproduction_steps",
                "reason": "At least one ordered reproduction step is required so reviewers can replay the issue.",
            })

        if not (finding.proven_impact.strip() or finding.impact.strip()):
            missing.append({
                "requirement": "impact_explanation",
                "reason": "Explain the demonstrated (proven) impact separately from theoretical risk.",
            })

        if vc in {"xss", "csrf", "clickjacking"}:
            required.append("screenshot_or_video")
            if not (present_kinds & {"screenshot", "video"}):
                missing.append({
                    "requirement": "screenshot_or_video",
                    "reason": f"UI-based issue ({vc}) requires a screenshot (PNG/JPG/WebP) or short video.",
                })
        elif vc in {"api_authorization", "sqli", "ssrf", "security_misconfig"}:
            required.append("http_artifact")
            if "http" not in present_kinds:
                missing.append({
                    "requirement": "http_artifact",
                    "reason": f"API/server issue ({vc}) requires a sanitized HTTP request/response artifact.",
                })
        elif vc in {"idor_bola", "broken_access_control", "auth_weakness"}:
            required.append("http_or_screenshot")
            if not (present_kinds & {"http", "screenshot", "video"}):
                missing.append({
                    "requirement": "http_or_screenshot",
                    "reason": f"Access-control/auth issue ({vc}) requires test-account HTTP trace or screenshot.",
                })
        else:
            required.append("any_evidence")
            if not active_ev:
                missing.append({
                    "requirement": "any_evidence",
                    "reason": "Attach at least one redacted evidence artifact before marking report-ready.",
                })

        return {
            "ready": len(missing) == 0,
            "required": required,
            "missing": missing,
            "active_evidence_count": len(active_ev),
        }

    def update_validation_status(
        self,
        *,
        finding_id: str,
        status: str,
        confidence: str = "medium",
        reward_amount: int | None = None,
        actor: str = "owner",
        note: str = "",
        reviewer_notes: str | None = None,
        manual_confirmation: bool = False,
        program_authorized: bool = True,
    ) -> Finding | None:
        st = status.strip().lower()
        if st not in ALLOWED_STATUSES:
            raise ValueError(f"Invalid finding status: {status}")

        current = self.get_finding(finding_id)
        if not current:
            return None

        if st == "submitted" and not manual_confirmation:
            raise ValueError("Marking a finding as 'submitted' requires explicit manual_confirmation=True.")

        if st == "report_ready":
            ev = self.list_evidence(finding_id=finding_id)
            gate = self.evaluate_evidence_gate(finding=current, evidence=ev, program_authorized=program_authorized)
            if not gate["ready"]:
                reasons = "; ".join(m["reason"] for m in gate["missing"])
                raise ValueError(f"Evidence quality gate blocked 'report_ready': {reasons}")

        now = utc_now_iso()
        with self.store.connect() as conn:
            sets = ["status=?", "confidence=?", "updated_at=?"]
            params: list[Any] = [st, confidence.strip().lower(), now]
            if reward_amount is not None:
                sets.append("reward_amount=?")
                params.append(max(0, int(reward_amount)))
            if reviewer_notes is not None:
                sets.append("reviewer_notes=?")
                params.append(redact_text(reviewer_notes))
            params.append(finding_id)
            conn.execute(f"UPDATE findings SET {', '.join(sets)} WHERE id=?", params)
            conn.execute(
                """
                INSERT INTO finding_status_history (finding_id, from_status, to_status, confidence, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (finding_id, current.status, st, confidence.strip().lower(), actor, redact_text(note), now),
            )
            conn.commit()
        return self.get_finding(finding_id)

    def get_status_history(self, finding_id: str) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM finding_status_history WHERE finding_id=? ORDER BY id DESC",
                (finding_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_evidence(
        self,
        *,
        finding_id: str,
        kind: str,
        label: str,
        content: str,
        session_id: str = "",
        target: str = "",
        description: str = "",
        provenance: dict[str, Any] | None = None,
    ) -> EvidenceItem:
        finding = self.get_finding(finding_id)
        if not finding:
            raise ValueError(f"Finding '{finding_id}' not found.")
        redacted = redact_text(content or "")
        encoded = redacted.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        item = EvidenceItem(
            id=new_id("ev"),
            finding_id=finding.id,
            program_id=finding.program_id,
            kind=kind.strip().lower(),
            label=label.strip(),
            content_redacted=redacted,
            sha256=digest,
            session_id=session_id.strip() or finding.session_id,
            target=target.strip() or finding.asset,
            description=redact_text(description),
            mime_type="text/plain",
            file_size=len(encoded),
            provenance=redact_value(provenance or {}),
        )
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO evidence (
                    id, finding_id, program_id, kind, label, content_redacted,
                    sha256, session_id, target, description, mime_type, file_size,
                    storage_relpath, deleted_at, provenance_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)
                """,
                (
                    item.id, item.finding_id, item.program_id, item.kind,
                    item.label, item.content_redacted, item.sha256,
                    item.session_id, item.target, item.description, item.mime_type,
                    item.file_size, json.dumps(item.provenance), item.created_at,
                ),
            )
            conn.commit()
        return item

    def add_file_evidence(
        self,
        *,
        finding_id: str,
        label: str,
        data: bytes,
        original_filename: str = "",
        session_id: str = "",
        target: str = "",
        description: str = "",
    ) -> EvidenceItem:
        finding = self.get_finding(finding_id)
        if not finding:
            raise ValueError(f"Finding '{finding_id}' not found.")
        detected_mime = detect_allowed_mime(data)
        if not detected_mime or detected_mime not in _UPLOAD_SIGNATURES:
            raise ValueError("Unsupported or invalid file format. Allowed magic bytes: PNG, JPG, WebP, WebM, MP4.")
        ext, kind, max_bytes = _UPLOAD_SIGNATURES[detected_mime]
        if len(data) > max_bytes:
            raise ValueError(f"File exceeds size limit ({len(data)} > {max_bytes} bytes).")

        ev_id = new_id("ev")
        # Generated UUID filename prevents path traversal completely
        safe_name = f"{ev_id}{ext}"
        self.store.evidence_dir.mkdir(parents=True, exist_ok=True)
        dest = (self.store.evidence_dir / safe_name).resolve()
        if not dest.is_relative_to(self.store.evidence_dir.resolve()):
            raise ValueError("Unsafe storage path rejected.")
        dest.write_bytes(data)

        digest = hashlib.sha256(data).hexdigest()
        item = EvidenceItem(
            id=ev_id,
            finding_id=finding.id,
            program_id=finding.program_id,
            kind=kind,
            label=label.strip(),
            content_redacted=f"[{kind.upper()} FILE: {detected_mime}, {len(data)} bytes]",
            sha256=digest,
            session_id=session_id.strip() or finding.session_id,
            target=target.strip() or finding.asset,
            description=redact_text(description),
            mime_type=detected_mime,
            file_size=len(data),
            storage_relpath=safe_name,
            provenance={"original_filename": Path(original_filename).name[:120]} if original_filename else {},
        )
        with self.store.connect() as conn:
            conn.execute(
                """
                INSERT INTO evidence (
                    id, finding_id, program_id, kind, label, content_redacted,
                    sha256, session_id, target, description, mime_type, file_size,
                    storage_relpath, deleted_at, provenance_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
                """,
                (
                    item.id, item.finding_id, item.program_id, item.kind,
                    item.label, item.content_redacted, item.sha256,
                    item.session_id, item.target, item.description, item.mime_type,
                    item.file_size, item.storage_relpath, json.dumps(item.provenance), item.created_at,
                ),
            )
            conn.commit()
        return item

    def resolve_evidence_file(self, evidence_id: str) -> tuple[Path, str] | None:
        with self.store.connect() as conn:
            r = conn.execute("SELECT storage_relpath, mime_type, deleted_at FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        if not r or r["deleted_at"] or not r["storage_relpath"]:
            return None
        path = (self.store.evidence_dir / r["storage_relpath"]).resolve()
        if not path.is_relative_to(self.store.evidence_dir.resolve()) or not path.is_file():
            return None
        return path, r["mime_type"]

    def soft_delete_evidence(self, evidence_id: str, actor: str = "owner", reason: str = "") -> bool:
        now = utc_now_iso()
        with self.store.connect() as conn:
            r = conn.execute("SELECT id, program_id, finding_id FROM evidence WHERE id=? AND deleted_at=''", (evidence_id,)).fetchone()
            if not r:
                return False
            conn.execute("UPDATE evidence SET deleted_at=? WHERE id=?", (now, evidence_id))
            conn.commit()
        self.store.log_audit(
            program_id=r["program_id"],
            action="evidence_soft_delete",
            target=evidence_id,
            actor=actor,
            allowed=True,
            reason=reason or "Explicit auditable evidence removal.",
            metadata={"finding_id": r["finding_id"]},
        )
        return True

    def verify_evidence_integrity(self, evidence_id: str) -> dict[str, Any]:
        with self.store.connect() as conn:
            r = conn.execute("SELECT * FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        if not r:
            return {"ok": False, "reason": "not_found"}
        if r["storage_relpath"]:
            path = (self.store.evidence_dir / r["storage_relpath"]).resolve()
            if not path.is_relative_to(self.store.evidence_dir.resolve()) or not path.is_file():
                return {"ok": False, "reason": "file_missing"}
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        else:
            actual = hashlib.sha256((r["content_redacted"] or "").encode("utf-8")).hexdigest()
        return {"ok": actual == r["sha256"], "expected": r["sha256"], "actual": actual}

    def list_evidence(self, finding_id: str = "", include_deleted: bool = False) -> list[EvidenceItem]:
        clauses: list[str] = []
        params: list[Any] = []
        if finding_id:
            clauses.append("finding_id=?")
            params.append(finding_id)
        if not include_deleted:
            clauses.append("deleted_at=''")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store.connect() as conn:
            rows = conn.execute(f"SELECT * FROM evidence {where} ORDER BY created_at DESC LIMIT 200", params).fetchall()
        return [
            EvidenceItem(
                id=r["id"],
                finding_id=r["finding_id"],
                program_id=r["program_id"],
                kind=r["kind"],
                label=r["label"],
                content_redacted=r["content_redacted"],
                sha256=r["sha256"],
                session_id=r["session_id"] or "",
                target=r["target"] or "",
                description=r["description"] or "",
                mime_type=r["mime_type"] or "text/plain",
                file_size=int(r["file_size"] or 0),
                storage_relpath=r["storage_relpath"] or "",
                deleted_at=r["deleted_at"] or "",
                provenance=json.loads(r["provenance_json"] or "{}"),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_finding(self, finding_id: str) -> Finding | None:
        with self.store.connect() as conn:
            r = conn.execute("SELECT * FROM findings WHERE id=?", (finding_id,)).fetchone()
        return self._row_to_finding(r) if r else None

    def list_findings(self, program_id: str = "", status: str = "") -> list[Finding]:
        clauses: list[str] = []
        params: list[Any] = []
        if program_id:
            clauses.append("program_id=?")
            params.append(program_id)
        if status:
            clauses.append("status=?")
            params.append(status.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store.connect() as conn:
            rows = conn.execute(f"SELECT * FROM findings {where} ORDER BY updated_at DESC", params).fetchall()
        return [self._row_to_finding(r) for r in rows]

    def _row_to_finding(self, r: Any) -> Finding:
        keys = set(r.keys())
        return Finding(
            id=r["id"],
            program_id=r["program_id"],
            asset=r["asset"],
            title=r["title"],
            vuln_class=r["vuln_class"],
            severity=r["severity"],
            status=r["status"],
            confidence=r["confidence"],
            fingerprint=r["fingerprint"],
            summary=r["summary"],
            expected_behavior=r["expected_behavior"],
            actual_behavior=r["actual_behavior"],
            repro_steps=json.loads(r["repro_steps_json"] or "[]"),
            impact=r["impact"],
            proven_impact=r["proven_impact"] if "proven_impact" in keys else "",
            theoretical_impact=r["theoretical_impact"] if "theoretical_impact" in keys else "",
            prerequisites=r["prerequisites"] if "prerequisites" in keys else "",
            reviewer_notes=r["reviewer_notes"] if "reviewer_notes" in keys else "",
            session_id=r["session_id"] if "session_id" in keys else "",
            remediation=r["remediation"],
            source_engine=r["source_engine"],
            lesson_id=r["lesson_id"],
            reward_amount=int(r["reward_amount"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
