"""Domain APIRouter module: routes_web."""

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
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request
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
    require_access = ctx.require_access
    require_auth = ctx.require_auth
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/web/capabilities")
    async def get_web_capabilities() -> dict[str, Any]:
        return web_intel.get_capabilities()

    @router.get("/api/web/cache/stats")
    async def get_web_cache_stats() -> dict[str, Any]:
        return web_intel.get_cache_stats()

    @router.get("/api/web/route")
    async def get_web_route(q: str = Query(..., min_length=1, max_length=400)) -> dict[str, Any]:
        internal_hits = 0
        if second_brain.db_path.is_file():
            try:
                internal_hits = len(second_brain.list_notes(query=q, limit=3))
            except Exception:
                pass
        return {"ok": True, "query": q, "internal_hits": internal_hits, **route_research_mode(q, internal_hits=internal_hits)}

    @router.post("/api/web/search", dependencies=[Depends(require_access)])
    async def post_web_search(body: WebSearchRequest) -> dict[str, Any]:
        return await web_intel.search(
            body.query,
            category=body.category,
            locale=body.locale,
            limit=body.limit,
            domain_filter=body.domain_filter,
            exclude_domains=body.exclude_domains,
            force_refresh=body.force_refresh,
        )

    @router.post("/api/web/fetch", dependencies=[Depends(require_access)])
    async def post_web_fetch(body: WebFetchRequest) -> dict[str, Any]:
        return await web_intel.fetch_url(
            body.url,
            force_refresh=body.force_refresh,
            allow_browser_escalation=body.allow_browser_escalation,
        )

    @router.post("/api/web/browse", dependencies=[Depends(require_access)])
    async def post_web_browse(body: WebBrowseRequest) -> dict[str, Any]:
        return await web_intel.browse_page(
            body.url,
            actions=body.actions or None,
            selectors=body.selectors or None,
            capture_json=body.capture_json,
            network_url_filter=body.network_url_filter,
            include_a11y=body.include_a11y,
            allow_downloads=body.allow_downloads,
            take_screenshot=body.screenshot,
            full_page=body.full_page,
            screenshot_selector=body.screenshot_selector,
            prefer_static=body.prefer_static,
        )

    @router.post("/api/web/crawl", dependencies=[Depends(require_access)])
    async def post_web_crawl(body: WebCrawlRequest) -> dict[str, Any]:
        return await web_intel.crawl_website(
            body.url,
            max_pages=body.max_pages,
            max_depth=body.max_depth,
            render_js=body.render_js,
            discover_sitemap=body.discover_sitemap,
            allowed_domains=body.allowed_domains or None,
            selectors=body.selectors or None,
            background=body.background,
        )

    @router.get("/api/web/crawl/{job_id}", dependencies=[Depends(require_access)])
    async def get_web_crawl(job_id: str, export_format: str = Query(default="", max_length=16)) -> dict[str, Any]:
        res = web_intel.get_crawl_status(job_id, export_format=export_format)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Crawl job not found"))
        return res

    @router.post("/api/web/crawl/{job_id}/resume", dependencies=[Depends(require_access)])
    async def post_web_crawl_resume(job_id: str) -> dict[str, Any]:
        res = await web_intel.resume_crawl(job_id)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "Crawl job not found"))
        return res

    @router.post("/api/web/research", dependencies=[Depends(require_access)])
    async def post_web_research(body: WebResearchRequest) -> dict[str, Any]:
        try:
            return await web_intel.research_topic(
                topic=body.topic,
                category=body.category,
                max_queries=body.max_queries,
                max_pages=body.max_pages,
                session_id=body.session_id,
                second_brain=second_brain,
                vector_engine=vector_engine if resolved_live else None,
                personal_os=personal_os,
                assimilate=body.assimilate,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/web/research/sessions", dependencies=[Depends(require_access)])
    async def get_web_research_sessions(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "sessions": web_intel.list_research_sessions(limit=limit)}

    @router.get("/api/web/research/sessions/{session_id}", dependencies=[Depends(require_access)])
    async def get_web_research_session(session_id: str) -> dict[str, Any]:
        sess = web_intel.get_research_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Research session not found")
        return {"ok": True, "session": sess}

    resuming_sessions: set[str] = set()

    @router.post("/api/web/research/sessions/{session_id}/resume", dependencies=[Depends(require_access)])
    async def post_web_research_resume(session_id: str, background_tasks: BackgroundTasks) -> dict[str, Any]:
        sess = web_intel.get_research_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Research session not found")
        if str(sess.get("status") or "") == "running" or session_id in resuming_sessions:
            raise HTTPException(status_code=409, detail="Research session is already running")
        topic = str(sess.get("topic") or "").strip()
        if len(topic) < 3:
            raise HTTPException(status_code=422, detail="Research session topic is unavailable")
        resuming_sessions.add(session_id)

        async def resume_task() -> None:
            try:
                await web_intel.research_topic(
                    topic=topic,
                    category="general",
                    max_queries=3,
                    max_pages=3,
                    session_id=session_id,
                    second_brain=second_brain,
                    vector_engine=vector_engine if resolved_live else None,
                    personal_os=personal_os,
                    assimilate=True,
                )
            finally:
                resuming_sessions.discard(session_id)

        background_tasks.add_task(resume_task)
        return {"ok": True, "session_id": session_id, "status": "queued"}

    @router.post("/api/web/research/sessions/{session_id}/cancel", dependencies=[Depends(require_access)])
    async def post_web_research_cancel(session_id: str) -> dict[str, Any]:
        return web_intel.cancel_research(session_id)

    return router
