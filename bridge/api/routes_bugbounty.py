"""Domain APIRouter module: routes_bugbounty (Isolated Bug Bounty Research Engine).

All business logic, policy enforcement, and SQLite storage live in `/bugbounty/`.
Disabling via `AOI_BUGBOUNTY_ENABLED=0` returns 503 cleanly without affecting
any unrelated Friday/AOI module.
"""

from __future__ import annotations

import base64
import binascii
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api.context import AppContext

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from bugbounty import is_module_enabled  # noqa: E402
from bugbounty.core.llm_adapter import ControlledLLMAdapter  # noqa: E402
from bugbounty.core.orchestrator import BugBountyEngine  # noqa: E402
from bugbounty.core.worker import BugBountyWorker  # noqa: E402


class ProgramCreateRequest(BaseModel):
    platform: str = Field(..., min_length=2, max_length=40)
    handle: str = Field(..., min_length=2, max_length=120)
    name: str = Field(..., min_length=2, max_length=160)
    url: str = Field(default="", max_length=512)
    program_type: str = Field(default="vdp", max_length=32)
    safe_harbor: bool = False
    reward_min: int = Field(default=0, ge=0)
    reward_max: int = Field(default=0, ge=0)
    in_scope: list[str] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    automation_policy: str = Field(default="passive_only", max_length=32)
    rate_limit_rps: float = Field(default=2.0, gt=0, le=5.0)
    source_url: str = Field(default="", max_length=512)
    raw_policy: str = Field(default="", max_length=32000)


class AuthorizationRequest(BaseModel):
    authorized: bool
    active_testing_approved: bool = False
    expires_at: str = Field(default="", max_length=64)
    allowed_methods: list[str] = Field(default_factory=lambda: ["GET", "HEAD", "OPTIONS"])
    max_requests_per_second: float = Field(default=2.0, gt=0, le=5.0)
    notes: str = Field(default="", max_length=1000)


class ScopeCheckRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    target: str = Field(..., min_length=1, max_length=512)


class PassiveReconRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    assets: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    endpoints: list[str] = Field(default_factory=list)


class SurfaceAnalyzeRequest(BaseModel):
    endpoints: list[str] = Field(default_factory=list)


class ControlledScanRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    target_asset: str = Field(..., min_length=1, max_length=512)
    mode: str = Field(default="passive_inventory", max_length=64)
    http_method: str = Field(default="GET", max_length=12)
    requested_rps: float = Field(default=1.0, gt=0, le=5.0)
    active: bool = False
    session_id: str = Field(default="", max_length=80)


class FindingCreateRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    asset: str = Field(..., min_length=1, max_length=512)
    title: str = Field(..., min_length=3, max_length=200)
    vuln_class: str = Field(..., min_length=2, max_length=64)
    severity: str = Field(default="medium", max_length=20)
    summary: str = Field(default="", max_length=4000)
    expected_behavior: str = Field(default="", max_length=2000)
    actual_behavior: str = Field(default="", max_length=2000)
    repro_steps: list[str] = Field(default_factory=list)
    impact: str = Field(default="", max_length=2000)
    proven_impact: str = Field(default="", max_length=2000)
    theoretical_impact: str = Field(default="", max_length=2000)
    prerequisites: str = Field(default="", max_length=1000)
    reviewer_notes: str = Field(default="", max_length=2000)
    session_id: str = Field(default="", max_length=80)
    remediation: str = Field(default="", max_length=2000)
    source_engine: str = Field(default="manual", max_length=64)


class FindingStatusRequest(BaseModel):
    status: str = Field(..., min_length=2, max_length=32)
    confidence: str = Field(default="medium", max_length=20)
    reward_amount: int | None = Field(default=None, ge=0)
    note: str = Field(default="", max_length=1000)
    reviewer_notes: str | None = Field(default=None, max_length=2000)
    manual_confirmation: bool = False


class EvidenceCreateRequest(BaseModel):
    finding_id: str = Field(..., min_length=1, max_length=80)
    kind: str = Field(default="http_artifact", max_length=32)
    label: str = Field(..., min_length=1, max_length=160)
    content: str = Field(..., min_length=1, max_length=65536)
    session_id: str = Field(default="", max_length=80)
    target: str = Field(default="", max_length=512)
    description: str = Field(default="", max_length=1000)


class EvidenceUploadRequest(BaseModel):
    finding_id: str = Field(..., min_length=1, max_length=80)
    label: str = Field(..., min_length=1, max_length=160)
    filename: str = Field(default="", max_length=255)
    content_base64: str = Field(..., min_length=1, max_length=35_000_000)
    session_id: str = Field(default="", max_length=80)
    target: str = Field(default="", max_length=512)
    description: str = Field(default="", max_length=1000)


class ReportDraftRequest(BaseModel):
    finding_id: str = Field(..., min_length=1, max_length=80)


class ReportUpdateRequest(BaseModel):
    markdown_body: str | None = Field(default=None, max_length=120000)
    status: str | None = Field(default=None, max_length=32)
    manual_confirmation: bool = False


class JobCreateRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    job_type: str = Field(..., min_length=2, max_length=64)
    idempotency_key: str = Field(..., min_length=3, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)


class LearningProgressRequest(BaseModel):
    lesson_id: str = Field(..., min_length=1, max_length=100)
    status: str = Field(..., min_length=2, max_length=24)
    notes: str = Field(default="", max_length=4000)
    quiz_score: int = Field(default=0, ge=0, le=100)


class SessionCreateRequest(BaseModel):
    program_id: str = Field(..., min_length=1, max_length=80)
    title: str = Field(..., min_length=2, max_length=160)
    stage: str = Field(default="discovery", max_length=32)


def _resolve_aoi_llm_config() -> dict[str, Any]:
    """Reuse Friday/AOI's existing configured router — never hardcode DeepSeek."""
    try:
        from friday_chat import resolve_provider_config  # type: ignore[import-not-found]

        return resolve_provider_config()
    except Exception:
        return {"configured": False, "source": "unavailable", "models": []}


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter(prefix="/api/bugbounty", tags=["bugbounty"])
    engine = BugBountyEngine(workspace_dir=ctx.workspace_dir)

    def _record_tokens(*, source: str, model: str, prompt_tokens: int, completion_tokens: int) -> None:
        if ctx.token_ledger is not None:
            ctx.token_ledger.record_event(
                source=source,
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )

    llm_adapter = ControlledLLMAdapter(
        store=engine.store,
        config_resolver=_resolve_aoi_llm_config,
        token_ledger_recorder=_record_tokens,
    )
    worker = BugBountyWorker(engine=engine, llm_adapter=llm_adapter)
    ctx.bugbounty_worker = worker  # type: ignore[attr-defined]

    def _require_enabled() -> BugBountyEngine:
        if not is_module_enabled():
            raise HTTPException(
                status_code=503,
                detail="Bug Bounty Research Engine is disabled (AOI_BUGBOUNTY_ENABLED=0).",
            )
        engine._ensure_ready()
        return engine

    @router.get("/overview")
    def bb_overview(_: str = Depends(ctx.require_access)) -> dict[str, Any]:
        return {"ok": True, **_require_enabled().get_overview()}

    @router.get("/friday-summary")
    def bb_friday_summary(_: str = Depends(ctx.require_access)) -> dict[str, Any]:
        return {"ok": True, **_require_enabled().build_friday_summary()}

    @router.get("/programs")
    def bb_list_programs(
        platform: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        items = []
        for p in eng.programs.list_programs(platform=platform):
            auth = eng.programs.get_authorization(p.id)
            items.append({**p.to_dict(), "authorization": auth.to_dict() if auth else None})
        return {"ok": True, "programs": items}

    @router.post("/programs")
    def bb_create_program(
        body: ProgramCreateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        prog = eng.programs.upsert_program(**body.model_dump())
        return {"ok": True, "program": prog.to_dict()}

    @router.post("/programs/{program_id}/authorization")
    def bb_set_authorization(
        program_id: str,
        body: AuthorizationRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        if not eng.programs.get_program(program_id):
            raise HTTPException(status_code=404, detail="Program not found")
        auth = eng.programs.set_authorization(
            program_id=program_id,
            authorized=body.authorized,
            active_testing_approved=body.active_testing_approved,
            approved_by="owner",
            expires_at=body.expires_at,
            allowed_methods=body.allowed_methods,
            max_requests_per_second=body.max_requests_per_second,
            notes=body.notes,
        )
        return {"ok": True, "authorization": auth.to_dict()}

    @router.get("/programs/{program_id}/policies")
    def bb_list_policies(
        program_id: str,
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, "snapshots": eng.programs.list_policy_snapshots(program_id)}

    @router.post("/scope/check")
    def bb_scope_check(
        body: ScopeCheckRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, **eng.check_scope(body.program_id, body.target)}

    @router.get("/assets")
    def bb_list_assets(
        program_id: str = Query(...),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, "assets": [a.to_dict() for a in eng.passive_recon.list_assets(program_id)]}

    @router.post("/recon/passive")
    def bb_passive_recon(
        body: PassiveReconRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        prog = eng.programs.get_program(body.program_id)
        if not prog:
            raise HTTPException(status_code=404, detail="Program not found")
        res = eng.passive_recon.register_assets(
            program=prog,
            assets=body.assets,
            technologies=body.technologies,
            endpoints=body.endpoints,
        )
        return {"ok": True, **res}

    @router.post("/surface/analyze")
    def bb_surface_analyze(
        body: SurfaceAnalyzeRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, **eng.attack_surface.analyze_endpoints(body.endpoints)}

    @router.get("/vuln-classes")
    def bb_vuln_classes(_: str = Depends(ctx.require_access)) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, "classes": eng.vuln_analysis.list_classes()}

    @router.get("/scans")
    def bb_list_scans(
        program_id: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, "runs": eng.scanner.list_runs(program_id=program_id)}

    @router.post("/scans/controlled")
    def bb_run_controlled_scan(
        body: ControlledScanRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        prog = eng.programs.get_program(body.program_id)
        if not prog:
            raise HTTPException(status_code=404, detail="Program not found")
        auth = eng.programs.get_authorization(body.program_id)
        res = eng.scanner.run_controlled_check(
            program=prog,
            auth=auth,
            target_asset=body.target_asset,
            mode=body.mode,
            http_method=body.http_method,
            requested_rps=body.requested_rps,
            active=body.active,
            session_id=body.session_id,
        )
        return {"ok": True, **res}

    @router.get("/sessions")
    def bb_list_sessions(
        program_id: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        return {"ok": True, "sessions": _require_enabled().list_sessions(program_id=program_id)}

    @router.post("/sessions")
    def bb_create_session(
        body: SessionCreateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        return {"ok": True, "session": _require_enabled().create_session(**body.model_dump())}

    @router.get("/findings")
    def bb_list_findings(
        program_id: str = Query(default=""),
        status: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {"ok": True, "findings": [f.to_dict() for f in eng.validation.list_findings(program_id=program_id, status=status)]}

    @router.post("/findings")
    def bb_create_finding(
        body: FindingCreateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        if not eng.programs.get_program(body.program_id):
            raise HTTPException(status_code=404, detail="Program not found")
        finding, deduplicated = eng.validation.record_finding(**body.model_dump())
        return {"ok": True, "finding": finding.to_dict(), "deduplicated": deduplicated}

    @router.get("/findings/{finding_id}")
    def bb_get_finding(
        finding_id: str,
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        finding = eng.validation.get_finding(finding_id)
        if not finding:
            raise HTTPException(status_code=404, detail="Finding not found")
        auth = eng.programs.get_authorization(finding.program_id)
        ev = eng.validation.list_evidence(finding_id=finding.id)
        gate = eng.validation.evaluate_evidence_gate(
            finding=finding,
            evidence=ev,
            program_authorized=bool(auth and auth.authorized),
        )
        return {
            "ok": True,
            "finding": finding.to_dict(),
            "evidence": [e.to_dict() for e in ev],
            "history": eng.validation.get_status_history(finding.id),
            "evidence_gate": gate,
        }

    @router.patch("/findings/{finding_id}")
    def bb_update_finding(
        finding_id: str,
        body: FindingStatusRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        current = eng.validation.get_finding(finding_id)
        if not current:
            raise HTTPException(status_code=404, detail="Finding not found")
        auth = eng.programs.get_authorization(current.program_id)
        try:
            updated = eng.validation.update_validation_status(
                finding_id=finding_id,
                status=body.status,
                confidence=body.confidence,
                reward_amount=body.reward_amount,
                note=body.note,
                reviewer_notes=body.reviewer_notes,
                manual_confirmation=body.manual_confirmation,
                program_authorized=bool(auth and auth.authorized),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Finding not found")
        return {"ok": True, "finding": updated.to_dict()}

    @router.get("/evidence")
    def bb_list_evidence(
        finding_id: str = Query(default=""),
        include_deleted: bool = Query(default=False),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        return {
            "ok": True,
            "evidence": [e.to_dict() for e in eng.validation.list_evidence(finding_id=finding_id, include_deleted=include_deleted)],
        }

    @router.post("/evidence")
    def bb_add_evidence(
        body: EvidenceCreateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        try:
            item = eng.validation.add_evidence(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"ok": True, "evidence": item.to_dict()}

    @router.post("/evidence/upload")
    def bb_upload_evidence(
        body: EvidenceUploadRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        raw_b64 = body.content_base64.split(",", 1)[1] if "," in body.content_base64 and body.content_base64.startswith("data:") else body.content_base64
        try:
            data = base64.b64decode(raw_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid base64 payload.") from exc
        try:
            item = eng.validation.add_file_evidence(
                finding_id=body.finding_id,
                label=body.label,
                data=data,
                original_filename=body.filename,
                session_id=body.session_id,
                target=body.target,
                description=body.description,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "evidence": item.to_dict()}

    @router.get("/evidence/{evidence_id}/file")
    def bb_get_evidence_file(
        evidence_id: str,
        _: str = Depends(ctx.require_access),
    ) -> FileResponse:
        eng = _require_enabled()
        resolved = eng.validation.resolve_evidence_file(evidence_id)
        if not resolved:
            raise HTTPException(status_code=404, detail="Evidence file not found")
        path, mime = resolved
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @router.post("/evidence/{evidence_id}/verify")
    def bb_verify_evidence(
        evidence_id: str,
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        return {"ok": True, **_require_enabled().validation.verify_evidence_integrity(evidence_id)}

    @router.delete("/evidence/{evidence_id}")
    def bb_delete_evidence(
        evidence_id: str,
        reason: str = Query(default=""),
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        deleted = _require_enabled().validation.soft_delete_evidence(evidence_id, reason=reason)
        if not deleted:
            raise HTTPException(status_code=404, detail="Evidence not found or already deleted")
        return {"ok": True, "deleted": True, "evidence_id": evidence_id}

    @router.get("/reports")
    def bb_list_reports(
        program_id: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        return {"ok": True, "reports": _require_enabled().reporting.list_reports(program_id=program_id)}

    @router.post("/reports/draft")
    def bb_draft_report(
        body: ReportDraftRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        finding = eng.validation.get_finding(body.finding_id)
        if not finding:
            raise HTTPException(status_code=404, detail="Finding not found")
        prog = eng.programs.get_program(finding.program_id)
        if not prog:
            raise HTTPException(status_code=404, detail="Program not found")
        ev = eng.validation.list_evidence(finding_id=finding.id)
        report = eng.reporting.generate_draft(program=prog, finding=finding, evidence=ev)
        return {"ok": True, "report": report}

    @router.patch("/reports/{report_id}")
    def bb_update_report(
        report_id: str,
        body: ReportUpdateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        try:
            updated = eng.reporting.update_report(
                report_id=report_id,
                markdown_body=body.markdown_body,
                status=body.status,
                manual_confirmation=body.manual_confirmation,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="Report not found")
        return {"ok": True, "report": updated}

    @router.get("/jobs")
    def bb_list_jobs(
        program_id: str = Query(default=""),
        _: str = Depends(ctx.require_access),
    ) -> dict[str, Any]:
        return {"ok": True, "jobs": _require_enabled().list_jobs(program_id=program_id)}

    @router.post("/jobs")
    def bb_enqueue_job(
        body: JobCreateRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        if not eng.programs.get_program(body.program_id):
            raise HTTPException(status_code=404, detail="Program not found")
        job, deduplicated = eng.enqueue_job(**body.model_dump())
        return {"ok": True, "job": job, "deduplicated": deduplicated}

    @router.get("/operations")
    def bb_operations(_: str = Depends(ctx.require_access)) -> dict[str, Any]:
        _require_enabled()
        return {"ok": True, **worker.get_status()}

    @router.post("/worker/tick")
    def bb_worker_tick(_: str = Depends(ctx.require_auth)) -> dict[str, Any]:
        _require_enabled()
        return {"ok": True, **worker.run_once()}

    @router.post("/notifications/{notification_id}/ack")
    def bb_ack_notification(
        notification_id: str,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        _require_enabled()
        ok = worker.acknowledge_notification(notification_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Notification not found")
        return {"ok": True, "acknowledged": True}

    @router.get("/learning")
    def bb_learning(_: str = Depends(ctx.require_access)) -> dict[str, Any]:
        return {"ok": True, "lessons": _require_enabled().learning.list_lessons_with_progress()}

    @router.post("/learning/progress")
    def bb_learning_progress(
        body: LearningProgressRequest,
        _: str = Depends(ctx.require_auth),
    ) -> dict[str, Any]:
        eng = _require_enabled()
        try:
            res = eng.learning.update_progress(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "progress": res}

    return router
