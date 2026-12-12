"""Domain APIRouter module: routes_learning."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from api.context import AppContext, sse_event as _sse_event
from api.schemas import *  # noqa: F401,F403
from cli_runner import (
    ALLOWED_PROTOCOLS,
    DEFAULT_NODES,
    run_cli_json,
    run_council,
    run_graph_link,
    run_graph_predict,
    run_learn_forget,
    run_node_action,
    run_protocol,
    run_sentinel,
    run_sim,
    run_verify_arbitrage,
    validate_node_action,
)
from friday_chat import get_chat_status, stream_friday_chat
from intel_engine import check_resource_guard
from live_telemetry import _now_wib_iso, _run_cli_path, probe_tailscale_nodes
from voice_engine import VOICE_CATALOG, synthesize_speech_with_meta, transcribe_audio
from web_intelligence import route_research_mode


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    resolved_workspace = ctx.workspace_dir
    resolved_live = ctx.live_mode
    resolved_pd_url = ctx.pocketdock_url
    resolved_pd_key = ctx.pocketdock_key
    resolved_token = ctx.api_token
    store = ctx.store
    telemetry_service = ctx.telemetry_service
    intel_engine = ctx.intel_engine
    second_brain = ctx.second_brain
    ops_engine = ctx.ops_engine
    proactive_engine = ctx.proactive_engine
    learning_engine = ctx.learning_engine
    vector_engine = ctx.vector_engine
    compute_mesh = ctx.compute_mesh
    personal_os = ctx.personal_os
    web_intel = ctx.web_intel
    require_auth = ctx.require_auth
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/learning/status")
    async def get_learning_status() -> dict[str, Any]:
        return learning_engine.get_status()

    @router.get("/api/learning/episodes", dependencies=[Depends(require_auth)])
    async def get_learning_episodes(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "episodes": await asyncio.to_thread(learning_engine.list_episodes, limit=limit)}

    @router.post("/api/learning/dream", dependencies=[Depends(require_auth)])
    async def post_learning_dream() -> dict[str, Any]:
        res = learning_engine.run_dream_consolidation(
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
        )
        ops_engine.record_automation_run("dream_consolidation", "ok", res["summary"], 0)
        return res

    @router.post("/api/learning/candidates/{candidate_id}/decide", dependencies=[Depends(require_auth)])
    async def post_learning_candidate_decide(
        candidate_id: int, body: LearningCandidateDecisionRequest
    ) -> dict[str, Any]:
        try:
            return learning_engine.decide_candidate(candidate_id, body.decision)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/learning/reflexions", dependencies=[Depends(require_auth)])
    async def post_learning_reflexion(body: ReflexionCreateRequest) -> dict[str, Any]:
        try:
            lesson = learning_engine.add_reflexion(
                symptom=body.symptom,
                root_cause=body.root_cause,
                preventive_rule=body.preventive_rule,
                trigger_keywords=body.trigger_keywords,
                source="manual",
            )
            return {"ok": True, "lesson": lesson}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/learning/reflexions/{lesson_id}", dependencies=[Depends(require_auth)])
    async def delete_learning_reflexion(lesson_id: int) -> dict[str, Any]:
        removed = learning_engine.delete_reflexion(lesson_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Reflexion not found")
        return {"ok": True, "removed": True}

    @router.post("/api/learning/predictions", dependencies=[Depends(require_auth)])
    async def post_learning_prediction(body: PredictionCreateRequest) -> dict[str, Any]:
        try:
            pred = learning_engine.add_prediction(
                claim=body.claim,
                domain=body.domain,
                probability=body.probability,
                due_date=body.due_date,
                causal_cause=body.causal_cause,
                causal_effect=body.causal_effect,
            )
            return {"ok": True, "prediction": pred}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/learning/predictions/{prediction_id}/resolve", dependencies=[Depends(require_auth)])
    async def post_learning_prediction_resolve(
        prediction_id: int, body: PredictionResolveRequest
    ) -> dict[str, Any]:
        try:
            return learning_engine.resolve_prediction(prediction_id, body.outcome, body.note)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/learning/gaps/scan", dependencies=[Depends(require_auth)])
    async def post_learning_gaps_scan() -> dict[str, Any]:
        return learning_engine.scan_knowledge_gaps(
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    @router.post("/api/learning/gaps/{gap_id}/research", dependencies=[Depends(require_auth)])
    async def post_learning_gap_research(gap_id: int) -> dict[str, Any]:
        try:
            return await learning_engine.research_gap(
                gap_id,
                intel_engine=intel_engine,
                second_brain=second_brain,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/learning/gaps/{gap_id}/dismiss", dependencies=[Depends(require_auth)])
    async def post_learning_gap_dismiss(gap_id: int) -> dict[str, Any]:
        if not learning_engine.dismiss_gap(gap_id):
            raise HTTPException(status_code=404, detail="Gap not found")
        return {"ok": True, "dismissed": True}

    @router.post("/api/learning/skills/crystallize", dependencies=[Depends(require_auth)])
    async def post_learning_skill_crystallize(
        body: SkillCrystallizeRequest | None = None,
    ) -> dict[str, Any]:
        return learning_engine.crystallize_skill_draft(
            topic=body.topic if body else None,
            ops_engine=ops_engine,
        )

    @router.post("/api/learning/skills/{draft_id}/install", dependencies=[Depends(require_auth)])
    async def post_learning_skill_install(draft_id: int) -> dict[str, Any]:
        try:
            return learning_engine.install_skill_draft(draft_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/learning/skills/{draft_id}/reject", dependencies=[Depends(require_auth)])
    async def post_learning_skill_reject(draft_id: int) -> dict[str, Any]:
        if not learning_engine.reject_skill_draft(draft_id):
            raise HTTPException(status_code=404, detail="Skill draft not found")
        return {"ok": True, "rejected": True}

    @router.get("/api/learning/facts/archived", dependencies=[Depends(require_auth)])
    async def get_archived_learning_facts(limit: int = Query(default=50, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "facts": learning_engine.list_archived_personal_facts(limit=limit)}

    @router.post("/api/learning/facts", dependencies=[Depends(require_auth)])
    async def post_learning_fact(body: PersonalFactCreateRequest) -> dict[str, Any]:
        try:
            fact = learning_engine.add_personal_fact(
                fact=body.fact,
                category=body.category,
                evidence=body.evidence or "manual",
                confidence=0.92,
            )
            if resolved_live and fact.get("id"):
                await asyncio.to_thread(
                    vector_engine.upsert_document,
                    doc_key=f"personal_fact:{fact['id']}",
                    kind="personal_fact",
                    title=f"Personal ({fact.get('category', 'context')})",
                    text=str(fact.get("fact") or ""),
                    meta={"id": fact["id"], "category": fact.get("category", "context"), "tier": fact.get("tier", 2), "first_mentioned_at": fact.get("first_mentioned_at"), "status": fact.get("status", "active")},
                )
            return {"ok": True, "fact": fact}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.put("/api/learning/facts/{fact_id}", dependencies=[Depends(require_auth)])
    async def put_learning_fact(fact_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = learning_engine.correct_personal_fact(
                fact_id,
                str(body.get("fact") or ""),
                category=body.get("category"),
                reason=str(body.get("reason") or "user_correction"),
                change_kind=str(body.get("change_kind") or "correction"),
            )
            if resolved_live:
                await asyncio.to_thread(vector_engine.delete_document, f"personal_fact:{fact_id}")
                await asyncio.to_thread(
                    vector_engine.upsert_document,
                    doc_key=f"personal_fact:{updated['id']}",
                    kind="personal_fact",
                    title=f"Personal ({updated.get('category', 'context')})",
                    text=str(updated.get("fact") or ""),
                    meta={"id": updated["id"], "category": updated.get("category", "context"), "tier": updated.get("tier", 2), "first_mentioned_at": updated.get("first_mentioned_at"), "status": updated.get("status", "active")},
                )
            return {"ok": True, "fact": updated}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/learning/facts/{fact_id}", dependencies=[Depends(require_auth)])
    async def delete_learning_fact(fact_id: int) -> dict[str, Any]:
        if not learning_engine.archive_personal_fact(fact_id):
            raise HTTPException(status_code=404, detail="Personal fact not found")
        if resolved_live:
            await asyncio.to_thread(vector_engine.delete_document, f"personal_fact:{fact_id}")
        return {"ok": True, "archived": True}

    @router.post("/api/learning/facts/{fact_id}/restore", dependencies=[Depends(require_auth)])
    async def post_restore_learning_fact(fact_id: int) -> dict[str, Any]:
        if not learning_engine.restore_personal_fact(fact_id):
            raise HTTPException(status_code=404, detail="Archived personal fact not found")
        fact = learning_engine.get_personal_fact(fact_id)
        if resolved_live and fact:
            await asyncio.to_thread(
                vector_engine.upsert_document,
                doc_key=f"personal_fact:{fact_id}",
                kind="personal_fact",
                title=f"Personal ({fact.get('category', 'context')})",
                text=str(fact.get("fact") or ""),
                meta={"id": fact_id, "category": fact.get("category", "context"), "tier": fact.get("tier", 2)},
            )
        return {"ok": True, "fact": fact}

    @router.get("/api/cognitive/identity")
    async def get_cognitive_identity() -> dict[str, Any]:
        return {"ok": True, "identity": learning_engine.get_identity_core()}

    @router.put("/api/cognitive/identity", dependencies=[Depends(require_auth)])
    async def put_cognitive_identity(body: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = learning_engine.update_identity_core(
                patch=body,
                explicit_user_approved=True,
                reason=str(body.get("reason") or "user_ui_update"),
            )
            return {"ok": True, "identity": updated}
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/cognitive/identity/restore/{version}", dependencies=[Depends(require_auth)])
    async def post_restore_identity(version: int) -> dict[str, Any]:
        try:
            return {"ok": True, "identity": learning_engine.restore_identity_revision(version)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/cognitive/personality")
    async def get_cognitive_personality() -> dict[str, Any]:
        return {"ok": True, **learning_engine.get_personality_state()}

    @router.post("/api/cognitive/personality/freeze", dependencies=[Depends(require_auth)])
    async def post_freeze_personality(body: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, **learning_engine.set_personality_frozen(bool(body.get("frozen", True)))}

    @router.post("/api/cognitive/personality/adjust", dependencies=[Depends(require_auth)])
    async def post_adjust_personality(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return learning_engine.adjust_personality_trait(
                trait=str(body.get("trait") or ""),
                delta=float(body.get("delta") or 0.0),
                reason=str(body.get("reason") or "user_feedback"),
                evidence=str(body.get("evidence") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/cognitive/personality/revert/{history_id}", dependencies=[Depends(require_auth)])
    async def post_revert_personality(history_id: int) -> dict[str, Any]:
        try:
            return {"ok": True, **learning_engine.revert_personality_change(history_id)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/cognitive/audit")
    async def get_cognitive_audit() -> dict[str, Any]:
        return learning_engine.audit_knowledge_coverage(
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    @router.post("/api/cognitive/cycle", dependencies=[Depends(require_auth)])
    async def post_cognitive_cycle(body: dict[str, Any] | None = None) -> dict[str, Any]:
        mode = str((body or {}).get("mode") or "manual")
        return await asyncio.to_thread(
            learning_engine.run_cognitive_cycle,
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            vector_engine=vector_engine if resolved_live else None,
            mode=mode,
        )

    @router.post("/api/cognitive/pause", dependencies=[Depends(require_auth)])
    async def post_cognitive_pause(body: dict[str, Any]) -> dict[str, Any]:
        paused = learning_engine.set_learning_paused(bool(body.get("paused", True)))
        return {"ok": True, "paused": paused}

    @router.get("/api/cognitive/journal")
    async def get_cognitive_journal(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
        return {
            "ok": True,
            "paused": learning_engine.is_learning_paused(),
            "entries": learning_engine.list_cognitive_journal(limit=limit),
        }

    @router.get("/api/cognitive/soak")
    async def get_cognitive_soak() -> dict[str, Any]:
        return learning_engine.get_soak_metrics()

    @router.get("/api/learning/contradictions", dependencies=[Depends(require_auth)])
    async def get_learning_contradictions(
        status: str | None = Query(default="open"),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "contradictions": learning_engine.list_contradictions(status=status, limit=limit),
        }

    @router.post("/api/learning/contradictions", dependencies=[Depends(require_auth)])
    async def post_learning_contradiction(body: dict[str, Any]) -> dict[str, Any]:
        item = learning_engine.record_contradiction(
            domain=str(body.get("domain") or "general"),
            claim_a=str(body.get("claim_a") or ""),
            claim_b=str(body.get("claim_b") or ""),
            source_a=str(body.get("source_a") or ""),
            date_a=str(body.get("date_a") or ""),
            source_b=str(body.get("source_b") or ""),
            date_b=str(body.get("date_b") or ""),
            explanation=str(body.get("explanation") or ""),
            suggested_resolution=str(body.get("suggested_resolution") or ""),
        )
        return {"ok": True, "contradiction": item}

    @router.post("/api/learning/contradictions/{contradiction_id}/resolve", dependencies=[Depends(require_auth)])
    async def post_resolve_contradiction(contradiction_id: int, body: dict[str, Any]) -> dict[str, Any]:
        updated = learning_engine.resolve_contradiction(
            contradiction_id,
            action=str(body.get("action") or "superseded"),
            note=str(body.get("note") or ""),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Contradiction not found.")
        return {"ok": True, "contradiction": updated}

    @router.get("/api/learning/source-trust", dependencies=[Depends(require_auth)])
    async def get_source_trust(
        domain: str | None = Query(default=None),
        limit: int = Query(default=40, ge=1, le=100),
    ) -> dict[str, Any]:
        return {"ok": True, "sources": learning_engine.list_source_trust(domain=domain, limit=limit)}

    @router.post("/api/learning/source-trust", dependencies=[Depends(require_auth)])
    async def post_source_trust(body: dict[str, Any]) -> dict[str, Any]:
        try:
            row = learning_engine.record_source_trust(
                domain=str(body.get("domain") or ""),
                topic_scope=str(body.get("topic_scope") or "general"),
                outcome=str(body.get("outcome") or "verified"),
                notes=str(body.get("notes") or ""),
            )
            return {"ok": True, "source": row}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/learning/lifecycle/overview", dependencies=[Depends(require_auth)])
    async def get_lifecycle_overview() -> dict[str, Any]:
        from knowledge_lifecycle import KnowledgeLifecycleEngine

        engine = KnowledgeLifecycleEngine(learning_engine, intel_engine=intel_engine)
        return await asyncio.to_thread(engine.get_overview)

    @router.post("/api/learning/lifecycle/run", dependencies=[Depends(require_auth)])
    async def post_lifecycle_run(body: dict[str, Any] | None = None) -> dict[str, Any]:
        from knowledge_lifecycle import KnowledgeLifecycleEngine

        payload = body or {}
        batch_limit = max(5, min(100, int(payload.get("batch_limit") or 40)))
        engine = KnowledgeLifecycleEngine(learning_engine, intel_engine=intel_engine)
        res = await asyncio.to_thread(engine.run_lifecycle_cycle, batch_limit=batch_limit)
        return {**res, "overview": await asyncio.to_thread(engine.get_overview)}

    @router.post("/api/learning/lifecycle/items/{item_type}/{item_id}/action", dependencies=[Depends(require_auth)])
    async def post_lifecycle_item_action(item_type: str, item_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from knowledge_lifecycle import KnowledgeLifecycleEngine

        engine = KnowledgeLifecycleEngine(learning_engine, intel_engine=intel_engine)
        action = str(body.get("action") or "").strip()
        level = int(body["level"]) if body.get("level") is not None else None
        res = await asyncio.to_thread(engine.apply_user_action, item_type, item_id, action, level=level)
        if not res.get("ok"):
            raise HTTPException(status_code=422, detail=res.get("error", "Action failed"))
        return res

    @router.post("/api/learning/lifecycle/config", dependencies=[Depends(require_auth)])
    async def post_lifecycle_config(body: dict[str, Any]) -> dict[str, Any]:
        from knowledge_lifecycle import KnowledgeLifecycleEngine

        engine = KnowledgeLifecycleEngine(learning_engine, intel_engine=intel_engine)
        cfg = await asyncio.to_thread(
            engine.update_config,
            review_days=int(body["review_days"]) if body.get("review_days") is not None else None,
            quarantine_hours=int(body["quarantine_hours"]) if body.get("quarantine_hours") is not None else None,
            auto_purge_paused=bool(body["auto_purge_paused"]) if body.get("auto_purge_paused") is not None else None,
        )
        return {"ok": True, "config": cfg}

    return router
