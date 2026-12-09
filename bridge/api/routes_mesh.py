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
from compute_mesh import CAMPUS_JOB, CAMPUS_WORKER_ID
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

    def compute_worker_id(body: dict[str, Any]) -> str:
        worker_id = str(body.get("worker_id") or "").strip()[:64]
        if worker_id.startswith("campus-"):
            raise HTTPException(status_code=422, detail="Use the scoped campus worker endpoint")
        return worker_id

    @router.post("/api/mesh/campus/devices/{worker_id}", dependencies=[Depends(ctx.require_privileged)])
    def pair_campus_device(worker_id: str, response: Response) -> dict[str, Any]:
        try:
            response.headers["Cache-Control"] = "no-store"
            return {"token": compute_mesh.set_campus_credential(worker_id)}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/mesh/campus/devices/{worker_id}", dependencies=[Depends(ctx.require_privileged)])
    def revoke_campus_device(worker_id: str) -> dict[str, Any]:
        try:
            compute_mesh.set_campus_credential(worker_id, revoke=True)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True}

    @router.post("/api/mesh/campus/sync", dependencies=[Depends(require_private_artifact_auth)])
    def enqueue_campus_sync(worker_id: str = Query(default="", max_length=64)) -> dict[str, Any]:
        if worker_id and not CAMPUS_WORKER_ID.fullmatch(worker_id):
            raise HTTPException(status_code=422, detail="Invalid campus worker ID")
        try:
            result = compute_mesh.enqueue_job(job_type=CAMPUS_JOB, payload={"worker_id": worker_id})
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"ok": True, "job_id": result["job"]["job_id"], "deduped": result["deduped"]}

    @router.delete("/api/mesh/campus/sync", dependencies=[Depends(require_private_artifact_auth)])
    def cancel_campus_sync() -> dict[str, Any]:
        return {"ok": True, "cancelled": compute_mesh.cancel_campus_job()}

    @router.post("/api/mesh/campus/devices/{worker_id}/{action}")
    async def campus_device_action(
        worker_id: str, action: str, request: Request,
        device_token: str = Header(default="", alias="X-AOI-Device-Token"),
    ) -> dict[str, Any]:
        if not await asyncio.to_thread(compute_mesh.verify_campus_credential, worker_id, device_token):
            raise HTTPException(status_code=401, detail="Invalid campus device credential")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 1_600_000:
                raise HTTPException(status_code=413, detail="Campus device request exceeds size limit")
            raw.extend(chunk)
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
        except (ValueError, UnicodeError) as exc:
            raise HTTPException(status_code=422, detail="Invalid campus device request") from exc

        def process() -> dict[str, Any]:
            with compute_mesh.campus_worker(worker_id, device_token):
                if action == "register":
                    return {"worker": compute_mesh.register_worker({
                        "worker_id": worker_id, "device_name": body.get("device_name"),
                        "platform": body.get("platform"), "capabilities": [CAMPUS_JOB],
                    })}
                if action == "heartbeat":
                    auth = body.get("campus_auth")
                    worker = compute_mesh.heartbeat_worker(
                        worker_id, telemetry={"campus_auth": str(auth)[:48]},
                        status_override=body.get("status_override"),
                    )
                    return {"worker": worker}
                if action == "claim":
                    job = compute_mesh.claim_next_job(worker_id, lease_seconds=45)
                    return {"job": {key: job[key] for key in ("job_id", "lease_token")} if job else None}
                job_id, lease_token = str(body.get("job_id") or ""), str(body.get("lease_token") or "")
                if action == "renew":
                    return {"active": compute_mesh.renew_campus_job(job_id, worker_id, lease_token)}
                if action == "complete":
                    result = compute_mesh.complete_job(
                        job_id, worker_id, lease_token=lease_token, ok=body.get("ok") is True,
                        result={"snapshot": body.get("snapshot")}, error=str(body.get("error") or ""),
                        campus_only=True,
                    )
                    return {"ok": result["ok"], "already_completed": result["already_completed"]}
                raise HTTPException(status_code=404, detail="Unknown campus device operation")

        try:
            return await asyncio.to_thread(process)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/api/mesh/status")
    async def get_mesh_status() -> dict[str, Any]:
        return compute_mesh.get_status()

    @router.post("/api/mesh/register", dependencies=[Depends(require_auth)])
    async def post_mesh_register(body: dict[str, Any]) -> dict[str, Any]:
        try:
            worker = compute_mesh.register_worker({**body, "worker_id": compute_worker_id(body)})
            return {"ok": True, "worker": worker}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/mesh/heartbeat", dependencies=[Depends(require_auth)])
    async def post_mesh_heartbeat(body: dict[str, Any]) -> dict[str, Any]:
        try:
            worker = compute_mesh.heartbeat_worker(
                compute_worker_id(body),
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
        if body.get("job_type") == CAMPUS_JOB:
            raise HTTPException(status_code=422, detail="Use the campus sync endpoint")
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
        job = compute_mesh.claim_next_job(compute_worker_id(body))
        return {"ok": True, "job": job}

    @router.post("/api/mesh/jobs/{job_id}/complete", dependencies=[Depends(require_auth)])
    async def post_mesh_complete(job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return compute_mesh.complete_job(
                job_id,
                compute_worker_id(body),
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
