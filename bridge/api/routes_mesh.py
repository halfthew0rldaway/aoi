"""Domain APIRouter module: routes_mesh."""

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

    @router.get("/api/mesh/status")
    async def get_mesh_status() -> dict[str, Any]:
        return compute_mesh.get_status()

    @router.post("/api/mesh/register", dependencies=[Depends(require_auth)])
    async def post_mesh_register(body: dict[str, Any]) -> dict[str, Any]:
        try:
            worker = compute_mesh.register_worker(body)
            return {"ok": True, "worker": worker}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/mesh/heartbeat", dependencies=[Depends(require_auth)])
    async def post_mesh_heartbeat(body: dict[str, Any]) -> dict[str, Any]:
        try:
            worker = compute_mesh.heartbeat_worker(
                str(body.get("worker_id") or ""),
                telemetry=body.get("telemetry") if isinstance(body.get("telemetry"), dict) else None,
                status_override=body.get("status_override"),
                pause_reason=str(body.get("pause_reason") or ""),
            )
            return {"ok": True, "worker": worker}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/mesh/authorize", dependencies=[Depends(require_auth)])
    async def post_mesh_authorize(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return compute_mesh.authorize_worker(
                str(body.get("worker_id") or ""),
                scope=str(body.get("scope") or "session"),
                profile=str(body.get("profile") or "eco"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/mesh/renew", dependencies=[Depends(require_auth)])
    async def post_mesh_renew(body: dict[str, Any]) -> dict[str, Any]:
        return compute_mesh.renew_session_lease(str(body.get("worker_id") or ""))

    @router.post("/api/mesh/revoke", dependencies=[Depends(require_auth)])
    async def post_mesh_revoke(body: dict[str, Any]) -> dict[str, Any]:
        return compute_mesh.revoke_worker(
            str(body.get("worker_id") or ""),
            reason=str(body.get("reason") or "manual_revoke"),
        )

    @router.post("/api/mesh/emergency-stop", dependencies=[Depends(require_auth)])
    async def post_mesh_emergency_stop() -> dict[str, Any]:
        return compute_mesh.emergency_stop(reason="user_emergency_stop")

    @router.post("/api/mesh/jobs", dependencies=[Depends(require_auth)])
    async def post_mesh_job(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return compute_mesh.enqueue_job(
                job_type=str(body.get("job_type") or ""),
                payload=body.get("payload") if isinstance(body.get("payload"), dict) else {},
                priority=int(body.get("priority") if body.get("priority") is not None else 3),
                dedup_key=body.get("dedup_key"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/mesh/jobs/claim", dependencies=[Depends(require_auth)])
    async def post_mesh_claim(body: dict[str, Any]) -> dict[str, Any]:
        job = compute_mesh.claim_next_job(str(body.get("worker_id") or ""))
        return {"ok": True, "job": job}

    @router.post("/api/mesh/jobs/{job_id}/complete", dependencies=[Depends(require_auth)])
    async def post_mesh_complete(job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return compute_mesh.complete_job(
                job_id,
                str(body.get("worker_id") or ""),
                ok=bool(body.get("ok", True)),
                lease_token=body.get("lease_token"),
                result=body.get("result") if isinstance(body.get("result"), dict) else None,
                error=body.get("error"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/mesh/diagnostic", dependencies=[Depends(require_auth)])
    async def post_mesh_diagnostic() -> dict[str, Any]:
        try:
            return compute_mesh.enqueue_diagnostic_job()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return router
