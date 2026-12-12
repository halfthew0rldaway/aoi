"""Domain APIRouter module: routes_intel."""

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

    def validate_intel_date(value: str | None, field_name: str) -> None:
        if value is None:
            return
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"{field_name} must be YYYY-MM-DD") from exc

    @router.get("/api/intel/status")
    async def get_intel_status() -> dict[str, Any]:
        return intel_engine.get_status_snapshot()

    @router.get("/api/intel/statistics")
    async def get_intel_statistics() -> dict[str, Any]:
        return intel_engine.get_knowledge_statistics()

    @router.get("/api/intel/coverage")
    async def get_intel_coverage() -> dict[str, Any]:
        return intel_engine.get_knowledge_coverage()

    @router.get("/api/intel/nodes")
    async def get_intel_nodes(
        q: str | None = Query(default=None, max_length=200),
        category: str | None = Query(default=None, max_length=80),
        status: str | None = Query(default=None, max_length=24),
        source: str | None = Query(default=None, max_length=160),
        lifecycle_class: str | None = Query(default=None, max_length=40),
        since: str | None = Query(default=None, max_length=10),
        until: str | None = Query(default=None, max_length=10),
        include_archived: bool = Query(default=False),
        include_expired: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=100),
        after_id: int | None = Query(default=None, ge=0),
    ) -> dict[str, Any]:
        validate_intel_date(since, "since")
        validate_intel_date(until, "until")
        try:
            return intel_engine.browse_nodes(
                query=q, category=category, status=status, source=source,
                lifecycle_class=lifecycle_class, since=since, until=until,
                include_archived=include_archived, include_expired=include_expired,
                limit=limit, after_id=after_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/intel/nodes/{node_id}")
    async def get_intel_node(node_id: int, include_archived: bool = Query(default=False)) -> dict[str, Any]:
        node = intel_engine.get_node(node_id, include_archived=include_archived)
        if node is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"node": node}

    @router.get("/api/intel/nodes/{node_id}/dependencies")
    async def get_intel_node_dependencies(node_id: int) -> dict[str, Any]:
        dependencies = intel_engine.get_knowledge_dependencies(node_id)
        if dependencies is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return dependencies

    @router.get("/api/intel/articles", dependencies=[Depends(require_auth)])
    async def get_intel_articles(
        q: str | None = Query(default=None, max_length=200),
        feed_id: str | None = Query(default=None, max_length=120),
        category: str | None = Query(default=None, max_length=80),
        status: str | None = Query(default=None, max_length=24),
        since: str | None = Query(default=None, max_length=10),
        until: str | None = Query(default=None, max_length=10),
        limit: int = Query(default=50, ge=1, le=100),
        after_url_hash: str | None = Query(default=None, max_length=64),
        include_content: bool = Query(default=False),
    ) -> dict[str, Any]:
        validate_intel_date(since, "since")
        validate_intel_date(until, "until")
        try:
            return intel_engine.browse_articles(
                query=q, feed_id=feed_id, category=category, status=status,
                since=since, until=until, limit=limit, after_url_hash=after_url_hash,
                include_content=include_content,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/intel/aggregate")
    async def get_intel_aggregate(category: str | None = Query(default=None, max_length=80)) -> dict[str, Any]:
        try:
            return intel_engine.aggregate_intel_by_topic(category=category)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/intel/timeline")
    async def get_intel_timeline(
        bucket: str = Query(default="month", pattern="^(day|week|month)$"),
        since: str | None = Query(default=None, max_length=10),
        until: str | None = Query(default=None, max_length=10),
    ) -> dict[str, Any]:
        validate_intel_date(since, "since")
        validate_intel_date(until, "until")
        return intel_engine.get_intel_timeline(bucket=bucket, since=since, until=until)

    @router.get("/api/intel/collection-summary")
    async def get_intel_collection_summary(
        category: str | None = Query(default=None, max_length=80),
        q: str | None = Query(default=None, max_length=200),
        since: str | None = Query(default=None, max_length=10),
        until: str | None = Query(default=None, max_length=10),
        include_archived: bool = Query(default=False),
        limit: int = Query(default=12, ge=1, le=20),
    ) -> dict[str, Any]:
        validate_intel_date(since, "since")
        validate_intel_date(until, "until")
        try:
            return intel_engine.summarize_intel_collection(
                category=category, query=q, since=since, until=until,
                include_archived=include_archived, limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/intel/usage", dependencies=[Depends(require_auth)])
    async def get_intel_usage(days: int = Query(default=30, ge=1, le=90)) -> dict[str, Any]:
        return intel_engine.get_knowledge_usage(days=days)

    @router.get("/api/intel/retention-candidates", dependencies=[Depends(require_auth)])
    async def get_intel_retention_candidates(limit: int = Query(default=50, ge=1, le=100)) -> dict[str, Any]:
        return intel_engine.review_retention_candidates(limit=limit)

    @router.get("/api/intel/curation/inventory")
    async def get_intel_curation_inventory() -> dict[str, Any]:
        return await asyncio.to_thread(
            intel_engine.curation.get_accurate_inventory,
            vector_engine=vector_engine,
        )

    @router.get("/api/intel/curation/queue", dependencies=[Depends(require_auth)])
    async def get_intel_curation_queue(
        category: str | None = Query(default=None, max_length=80),
        recommendation: str | None = Query(default=None, max_length=32),
        decision_status: str | None = Query(default="pending", max_length=24),
        freshness: str | None = Query(default=None, max_length=24),
        reason: str | None = Query(default=None, max_length=120),
        q: str | None = Query(default=None, max_length=160),
        sort: str = Query(default="priority", max_length=24),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        return intel_engine.curation.list_review_queue(
            category=category,
            recommendation=recommendation,
            decision_status=decision_status,
            freshness=freshness,
            reason=reason,
            query=q,
            sort=sort,
            limit=limit,
            offset=offset,
        )

    @router.get("/api/intel/curation/runs", dependencies=[Depends(require_auth)])
    async def get_intel_curation_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {
            "runs": intel_engine.curation.get_runs(limit=limit),
            "schedule": {
                "daily": "03:00 WIB incremental evaluation (Stage A + bounded Stage B, review queue only)",
                "weekly": "Sunday 04:00 WIB deeper retention & utility assessment (review queue only)",
                "permanent_deletion_auto": False,
            },
        }

    @router.post("/api/intel/curation/run", dependencies=[Depends(require_auth)])
    async def post_intel_curation_run(body: IntelCurationRunRequest | None = None) -> dict[str, Any]:
        req = body or IntelCurationRunRequest()
        return await asyncio.to_thread(
            intel_engine.curation.run_curation_cycle,
            mode=req.mode,
            dry_run=req.dry_run,
            use_stage_b=req.use_stage_b,
            use_llm=req.use_llm,
            limit=req.limit,
            force_reevaluate=req.force_reevaluate,
            vector_engine=vector_engine,
        )

    @router.post("/api/intel/curation/queue/{queue_id}/decide", dependencies=[Depends(require_auth)])
    async def post_intel_curation_decide(
        queue_id: int,
        body: IntelCurationDecisionRequest,
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> dict[str, Any]:
        actor = ctx.request_principal(request, authorization, ingress_assertion)
        try:
            return await asyncio.to_thread(
                intel_engine.curation.decide_queue_item,
                queue_id,
                decision=body.decision,
                actor=actor,
                override_action=body.override_action,
                note=body.note,
                confirm_permanent_removal=body.confirm_permanent_removal,
                vector_engine=vector_engine,
                learning_engine=learning_engine,
                store=store,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/intel/curation/queue/bulk-decide", dependencies=[Depends(require_auth)])
    async def post_intel_curation_bulk_decide(
        body: IntelCurationBulkDecisionRequest,
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> dict[str, Any]:
        actor = ctx.request_principal(request, authorization, ingress_assertion)
        return await asyncio.to_thread(
            intel_engine.curation.bulk_decide_queue,
            queue_ids=body.queue_ids,
            approve_all_reviewed=body.approve_all_reviewed,
            decision=body.decision,
            override_action=body.override_action,
            note=body.note,
            confirm_permanent_removal=body.confirm_permanent_removal,
            actor=actor,
            vector_engine=vector_engine,
            learning_engine=learning_engine,
            store=store,
        )

    @router.post("/api/intel/curation/reconcile", dependencies=[Depends(require_auth)])
    async def post_intel_curation_reconcile() -> dict[str, Any]:
        return await asyncio.to_thread(
            intel_engine.curation.reconcile_tombstones,
            vector_engine=vector_engine,
            learning_engine=learning_engine,
        )

    @router.get("/api/intel/curation/audit", dependencies=[Depends(require_auth)])
    async def get_intel_curation_audit(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
        return intel_engine.curation.get_audit_history(limit=limit)

    @router.get("/api/intel/markets")
    async def get_intel_markets(force: bool = Query(default=False)) -> dict[str, Any]:
        return await intel_engine.get_live_markets(force=force)

    @router.get("/api/intel/progress")
    async def get_intel_progress() -> dict[str, Any]:
        return {
            **intel_engine.live_progress,
            "guard": check_resource_guard(),
            "checked_at": _now_wib_iso(),
        }

    @router.post("/api/intel/crawl", dependencies=[Depends(require_auth)])
    async def post_intel_crawl(body: IntelCrawlRequest | None = None) -> dict[str, Any]:
        req = body or IntelCrawlRequest()
        if req.sync:
            claim = intel_engine.claim_tracked_cycle("manual")
            if claim is None:
                return {"ok": False, "started": False, "error": "Crawl cycle already in progress", "progress": dict(intel_engine.live_progress)}
            return await intel_engine.run_claimed_cycle(claim, categories=req.categories, force=req.force)
        if intel_engine.live_progress["state"] in {"preflight", "crawling", "synthesizing", "consolidating"}:
            return {"ok": True, "started": False, "progress": dict(intel_engine.live_progress)}
        claim = intel_engine.claim_tracked_cycle("manual")
        if claim is None:
            return {"ok": True, "started": False, "progress": dict(intel_engine.live_progress)}
        asyncio.create_task(
            intel_engine.run_claimed_cycle(claim, categories=req.categories, force=req.force)
        )
        return {"ok": True, "started": True, "run_id": claim.get("id"), "progress": dict(intel_engine.live_progress)}

    @router.post("/api/intel/nodes/{node_id}/status", dependencies=[Depends(require_auth)])
    async def post_intel_node_status(node_id: int, body: IntelNodeStatusRequest) -> dict[str, Any]:
        try:
            updated = (
                intel_engine.archive_node(node_id)
                if body.status == "archived"
                else intel_engine.set_node_status(node_id, body.status)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @router.post("/api/intel/nodes/{node_id}/archive", dependencies=[Depends(require_auth)])
    async def post_intel_node_archive(node_id: int) -> dict[str, Any]:
        updated = intel_engine.archive_node(node_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        try:
            await asyncio.to_thread(vector_engine.delete_document, f"intel_node:{node_id}")
        except Exception:
            pass
        return {"ok": True, "node": updated, "permanent_deletion": False}

    @router.post("/api/intel/nodes/{node_id}/restore", dependencies=[Depends(require_auth)])
    async def post_intel_node_restore(node_id: int) -> dict[str, Any]:
        updated = intel_engine.restore_archived_node(node_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated, "reindex_required": True}

    @router.post("/api/intel/nodes/{node_id}/pin", dependencies=[Depends(require_auth)])
    async def post_intel_node_pin(node_id: int, body: IntelNodePinRequest) -> dict[str, Any]:
        updated = intel_engine.set_node_pin(node_id, body.pinned)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @router.post("/api/intel/nodes/{node_id}/protection", dependencies=[Depends(require_auth)])
    async def post_intel_node_protection(node_id: int, body: IntelNodeProtectionRequest) -> dict[str, Any]:
        updated = intel_engine.set_node_protection(node_id, body.protected, body.reason)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @router.post("/api/intel/nodes/{node_id}/lifecycle", dependencies=[Depends(require_auth)])
    async def post_intel_node_lifecycle(node_id: int, body: IntelNodeLifecycleRequest) -> dict[str, Any]:
        try:
            updated = intel_engine.set_node_lifecycle_class(node_id, body.lifecycle_class)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @router.post("/api/intel/categories/{category}/protection", dependencies=[Depends(require_auth)])
    async def post_intel_category_protection(category: str, body: IntelCategoryProtectionRequest) -> dict[str, Any]:
        try:
            policy = intel_engine.set_category_protection(category, body.protected)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "policy": policy}

    @router.post("/api/intel/categories/{category}/lifecycle", dependencies=[Depends(require_auth)])
    async def post_intel_category_lifecycle(category: str, body: IntelCategoryLifecycleRequest) -> dict[str, Any]:
        try:
            policy = intel_engine.set_category_lifecycle_class(category, body.lifecycle_class)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "policy": policy}

    @router.post("/api/intel/rollback", dependencies=[Depends(require_auth)])
    async def post_intel_rollback(body: IntelRollbackRequest | None = None) -> dict[str, Any]:
        req = body or IntelRollbackRequest()
        return intel_engine.rollback_batch(req.batch_id)

    @router.post("/api/intel/maintain", dependencies=[Depends(require_auth)])
    async def post_intel_maintain() -> dict[str, Any]:
        return intel_engine.maintain_database()

    @router.post("/api/intel/scheduler", dependencies=[Depends(require_auth)])
    async def post_intel_scheduler(body: IntelSchedulerRequest) -> dict[str, Any]:
        enabled = intel_engine.toggle_auto_scheduler(body.enabled)
        return {"ok": True, "auto_scheduler": enabled}

    @router.post("/api/intel/crawl-topic", dependencies=[Depends(require_auth)])
    async def post_intel_crawl_topic(body: IntelCustomTopicRequest) -> dict[str, Any]:
        return await intel_engine.crawl_custom_topic(body.topic, body.category)

    @router.get("/api/intel/digest")
    async def get_intel_digest() -> dict[str, Any]:
        return {"ok": True, "digest": intel_engine.get_daily_digest(force=False)}

    @router.post("/api/intel/digest", dependencies=[Depends(require_auth)])
    async def post_intel_digest_refresh() -> dict[str, Any]:
        return {"ok": True, "digest": intel_engine.get_daily_digest(force=True)}

    @router.get("/api/intel/bom")
    async def get_intel_bom() -> dict[str, Any]:
        return {"ok": True, "targets": intel_engine.refresh_hardware_targets()}

    @router.post("/api/intel/bom/refresh", dependencies=[Depends(require_auth)])
    async def post_intel_bom_refresh() -> dict[str, Any]:
        return {"ok": True, "targets": await intel_engine.sniper_refresh_hardware_targets()}

    @router.post("/api/intel/bom/{bom_id}/target", dependencies=[Depends(require_auth)])
    async def post_intel_bom_target(bom_id: str, body: BomTargetBudgetRequest) -> dict[str, Any]:
        updated = intel_engine.update_hardware_target_budget(bom_id, body.target_price_idr)
        if updated is None:
            raise HTTPException(status_code=404, detail="Hardware target not found")
        return {"ok": True, "target": updated}

    @router.get("/api/intel/morning-brief", dependencies=[Depends(require_auth)])
    async def get_intel_morning_brief() -> dict[str, Any]:
        campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
        return {"ok": True, "brief": intel_engine.generate_morning_brief(campus_data=campus, force=False)}

    @router.post("/api/intel/morning-brief", dependencies=[Depends(require_auth)])
    async def post_intel_morning_brief() -> dict[str, Any]:
        campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
        return {"ok": True, "brief": intel_engine.generate_morning_brief(campus_data=campus, force=True, notify=True)}

    @router.post("/api/intel/alerts/ack-all", dependencies=[Depends(require_auth)])
    async def post_intel_alerts_ack_all() -> dict[str, Any]:
        return {"ok": True, "acknowledged": intel_engine.ack_alert(None)}

    @router.post("/api/intel/alerts/{alert_id}/ack", dependencies=[Depends(require_auth)])
    async def post_intel_alert_ack(alert_id: int) -> dict[str, Any]:
        return {"ok": True, "acknowledged": intel_engine.ack_alert(alert_id)}

    @router.post("/api/intel/nodes/{node_id}/link-edge", dependencies=[Depends(require_auth)])
    async def post_intel_node_link_edge(node_id: int) -> dict[str, Any]:
        nodes = intel_engine.list_nodes(limit=100)
        match = next((n for n in nodes if int(n["id"]) == node_id), None)
        if not match:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        sug = (match.get("metrics") or {}).get("suggested_edge") or {
            "cause": match["topic_key"].split(":")[-1][:40],
            "relation": "informs",
            "effect": f"friday_{match['category']}_context",
            "confidence": 0.8,
        }
        edge = store.link_overlay(
            cause=str(sug.get("cause") or match["topic_key"]),
            relation=str(sug.get("relation") or "informs"),
            effect=str(sug.get("effect") or "friday_context"),
            confidence=float(sug.get("confidence") or 0.8),
        )
        return {"ok": True, "edge": edge}

    @router.get("/api/intel/scheduler/systemd")
    async def get_intel_systemd_status() -> dict[str, Any]:
        return {"ok": True, **intel_engine.get_systemd_timer_status()}

    @router.post("/api/intel/scheduler/systemd", dependencies=[Depends(require_auth)])
    async def post_intel_systemd_toggle(body: IntelSystemdTimerRequest) -> dict[str, Any]:
        return {"ok": True, **intel_engine.set_systemd_timer(body.enabled)}

    @router.post("/api/intel/watchlists", dependencies=[Depends(require_auth)])
    async def post_intel_watchlist(body: IntelWatchlistCreateRequest) -> dict[str, Any]:
        wl = intel_engine.add_watchlist(body.label, body.kind, body.pattern, body.threshold)
        return {"ok": True, "watchlist": wl}

    @router.post("/api/intel/watchlists/{wl_id}/toggle", dependencies=[Depends(require_auth)])
    async def post_intel_watchlist_toggle(wl_id: str, body: IntelToggleRequest) -> dict[str, Any]:
        wl = intel_engine.toggle_watchlist(wl_id, body.enabled)
        if wl is None:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        return {"ok": True, "watchlist": wl}

    @router.post("/api/intel/cli/{cli_name}/run", dependencies=[Depends(require_auth)])
    async def post_intel_run_cli(cli_name: str) -> dict[str, Any]:
        import time as _t

        allow_args: dict[str, list[str]] = {
            "friday-doctor": ["--json"],
            "friday-sentinel": ["--json"],
            "friday-verify": ["--model", "deepseek-v4.1-flash:fast", "--json"],
            "gameradar": ["deals", "--json"],
            "ghradar": ["trending", "--json"],
            "kulon": ["json"],
        }
        args = allow_args.get(cli_name)
        if args is None:
            raise HTTPException(status_code=400, detail=f"CLI '{cli_name}' is not allowlisted for direct HUD execution")
        t0 = _t.monotonic()
        rc, out, err = await _run_cli_path(resolved_workspace, cli_name, args, timeout=18.0)
        elapsed = int((_t.monotonic() - t0) * 1000)
        summary = (out or err or f"exit {rc}")[:200]
        intel_engine.record_cli_run(cli_name, elapsed, rc, summary)
        return {"ok": rc == 0, "cli_name": cli_name, "duration_ms": elapsed, "exit_code": rc, "output": out[:2000], "error": err[:400]}

    @router.get("/api/intel/ai-landscape")
    async def get_ai_landscape(
        entity_type: str = Query(default="model"),
        benchmark_id: str | None = Query(default=None),
        view: str | None = Query(default=None),
        open_weight_only: bool = Query(default=False),
        independent_only: bool = Query(default=False),
        q: str | None = Query(default=None),
        sort_by: str = Query(default="rank"),
        limit: int = Query(default=50, ge=1, le=100),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        assert ctx.ai_leaderboard is not None
        if refresh:
            await ctx.ai_leaderboard.refresh_all()
        return await asyncio.to_thread(
            ctx.ai_leaderboard.query_landscape,
            entity_type=entity_type,
            benchmark_id=benchmark_id,
            view=view,
            open_weight_only=open_weight_only,
            independent_only=independent_only,
            query=q,
            sort_by=sort_by,
            limit=limit,
        )

    @router.post("/api/intel/ai-landscape/refresh", dependencies=[Depends(require_auth)])
    async def post_ai_landscape_refresh() -> dict[str, Any]:
        assert ctx.ai_leaderboard is not None
        return await ctx.ai_leaderboard.refresh_all()

    @router.get("/api/intel/briefings/preview", dependencies=[Depends(require_auth)])
    async def get_daily_briefing_preview(
        window: str = Query(default="morning", pattern="^(morning|midday|evening|night)$"),
    ) -> dict[str, Any]:
        from daily_briefing import DailyBriefingEngine

        dbe = DailyBriefingEngine(intel_engine)
        art_page = await asyncio.to_thread(intel_engine.browse_articles, limit=40)
        articles = list(art_page.get("items") or [])
        commitments = await asyncio.to_thread(ctx.personal_os.list_open_loops, status="open", limit=10)
        return await asyncio.to_thread(
            dbe.build_briefing,
            window=window,
            articles=articles,
            commitments=commitments,
        )

    @router.post("/api/intel/briefings/deliver", dependencies=[Depends(require_auth)])
    async def post_daily_briefing_deliver(body: dict[str, Any] | None = None) -> dict[str, Any]:
        from daily_briefing import DailyBriefingEngine

        payload = body or {}
        window = str(payload.get("window") or "morning")
        if window not in {"morning", "midday", "evening", "night"}:
            raise HTTPException(status_code=422, detail="Invalid briefing window")
        dry_run = bool(payload.get("dry_run", False))
        dbe = DailyBriefingEngine(intel_engine)
        art_page = await asyncio.to_thread(intel_engine.browse_articles, limit=40)
        articles = list(art_page.get("items") or [])
        commitments = await asyncio.to_thread(ctx.personal_os.list_open_loops, status="open", limit=10)
        return await dbe.deliver_briefing(
            window=window,
            ops_engine=ctx.ops_engine,
            articles=articles,
            commitments=commitments,
            dry_run=dry_run,
        )

    @router.get("/api/intel/briefings/preferences", dependencies=[Depends(require_auth)])
    async def get_daily_briefing_preferences() -> dict[str, Any]:
        from daily_briefing import DailyBriefingEngine

        dbe = DailyBriefingEngine(intel_engine)
        return {"ok": True, "preferences": await asyncio.to_thread(dbe.get_preferences)}

    @router.post("/api/intel/briefings/preferences", dependencies=[Depends(require_auth)])
    async def post_daily_briefing_preferences(body: dict[str, Any]) -> dict[str, Any]:
        from daily_briefing import DailyBriefingEngine

        dbe = DailyBriefingEngine(intel_engine)
        return {"ok": True, "preferences": await asyncio.to_thread(dbe.update_preferences, body)}

    @router.get("/api/intel/briefings/history", dependencies=[Depends(require_auth)])
    async def get_daily_briefing_history(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        from daily_briefing import DailyBriefingEngine

        dbe = DailyBriefingEngine(intel_engine)
        return {"ok": True, "deliveries": await asyncio.to_thread(dbe.list_deliveries, limit=limit)}

    return router
