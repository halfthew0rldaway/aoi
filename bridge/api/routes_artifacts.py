"""Domain APIRouter module: routes_artifacts."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from api.context import AppContext, sse_event as _sse_event
from api.schemas import *  # noqa: F401,F403
from artifacts.service import share_link_configured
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
    require_privileged = ctx.require_privileged
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/artifacts", dependencies=[Depends(require_private_artifact_auth)])
    async def list_artifacts(
        q: str = Query(default="", max_length=120),
        format: str = Query(default="", max_length=16),
        conversation_id: str = Query(default="", max_length=256),
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0, le=100_000),
    ) -> dict[str, Any]:
        try:
            records, total = await asyncio.to_thread(
                _get_artifact_service().store.search,
                query=q,
                file_format=format,
                conversation_id=conversation_id,
                limit=limit,
                offset=offset,
            )
        except Exception as exc:
            raise _artifact_error(exc) from exc
        return jsonable_encoder({
            "ok": True,
            "artifacts": records,
            "total": total,
            "limit": limit,
            "offset": offset,
        })

    @router.get("/api/artifacts/capabilities", dependencies=[Depends(require_private_artifact_auth)])
    async def get_artifact_capabilities() -> dict[str, Any]:
        return jsonable_encoder(_get_artifact_service().capabilities())

    @router.post("/api/artifacts", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
    async def create_artifact(body: ArtifactCreateRequest) -> dict[str, Any]:
        try:
            service = _get_artifact_service()
            record = await asyncio.to_thread(
                service.create,
                body.spec,
                conversation_id=body.conversation_id,
                turn_id=body.turn_id,
            )
        except Exception as exc:
            raise _artifact_error(exc) from exc
        return jsonable_encoder(record)

    @router.get("/api/artifacts/{artifact_id}/versions", dependencies=[Depends(require_private_artifact_auth)])
    async def list_artifact_versions(artifact_id: str) -> dict[str, Any]:
        records = await asyncio.to_thread(_get_artifact_service().store.list_versions, artifact_id)
        if not records:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return jsonable_encoder({"ok": True, "artifacts": records})

    @router.get("/api/artifacts/{artifact_id}", dependencies=[Depends(require_private_artifact_auth)])
    async def get_artifact_metadata(artifact_id: str) -> dict[str, Any]:
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return jsonable_encoder(record)

    @router.get("/api/artifacts/{artifact_id}/download", dependencies=[Depends(require_private_artifact_auth)])
    async def download_artifact(artifact_id: str) -> FileResponse:
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return _artifact_file(record, disposition="attachment")

    @router.get("/api/artifacts/{artifact_id}/preview", dependencies=[Depends(require_private_artifact_auth)])
    async def preview_artifact(artifact_id: str) -> FileResponse:
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if record.format not in {
            ArtifactFormat.PDF,
            ArtifactFormat.PNG,
            ArtifactFormat.SVG,
            ArtifactFormat.HTML,
            ArtifactFormat.TXT,
            ArtifactFormat.MARKDOWN,
            ArtifactFormat.CSV,
            ArtifactFormat.JSON,
            ArtifactFormat.YAML,
        }:
            raise HTTPException(status_code=415, detail=f"Preview is not available for {record.format.value}")
        return _artifact_file(record, disposition="inline")

    @router.post("/api/artifacts/{artifact_id}/revise", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
    async def revise_artifact(artifact_id: str, body: ArtifactReviseRequest) -> dict[str, Any]:
        try:
            service = _get_artifact_service()
            record = await asyncio.to_thread(service.revise, artifact_id, body.spec, turn_id=body.turn_id)
        except Exception as exc:
            raise _artifact_error(exc) from exc
        return jsonable_encoder(record)

    @router.post("/api/artifacts/{artifact_id}/convert", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
    async def convert_artifact(artifact_id: str, body: ArtifactConvertRequest) -> dict[str, Any]:
        try:
            service = _get_artifact_service()
            record = await asyncio.to_thread(
                service.convert,
                artifact_id,
                body.target_format.value,
                turn_id=body.turn_id,
            )
        except Exception as exc:
            raise _artifact_error(exc) from exc
        return jsonable_encoder(record)

    @router.post("/api/artifacts/{artifact_id}/share-link", dependencies=[Depends(require_private_artifact_auth)])
    async def create_artifact_share_link(artifact_id: str) -> dict[str, Any]:
        service = _get_artifact_service()
        record = service.get(artifact_id)
        if record is None or service.store.resolve_path(artifact_id) is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        share_key = os.environ.get("AOI_ARTIFACT_SHARE_KEY", "")
        public_base = os.environ.get("AOI_PUBLIC_BASE_URL", "")
        base = urlsplit(public_base)
        if not share_link_configured():
            raise HTTPException(status_code=503, detail="Temporary artifact sharing is not configured")
        expires = int(time.time()) + 900
        signature = hmac.new(
            share_key.encode("utf-8"),
            f"{artifact_id}\n{expires}".encode("utf-8"),
            "sha256",
        ).hexdigest()
        prefix = base.path.rstrip("/")
        path = f"{prefix}/api/artifacts/{artifact_id}/shared-download"
        return {
            "url": f"{base.scheme}://{base.netloc}{path}?expires={expires}&sig={signature}",
            "expires_at": expires,
            "expires_in_seconds": 900,
        }

    @router.get("/api/artifacts/{artifact_id}/shared-download")
    async def download_shared_artifact(artifact_id: str, expires: str, sig: str) -> FileResponse:
        share_key = os.environ.get("AOI_ARTIFACT_SHARE_KEY", "")
        if len(share_key) < 16 or not expires.isdigit() or not re.fullmatch(r"[a-f0-9]{64}", sig):
            raise HTTPException(status_code=403, detail="Invalid or expired artifact share link")
        expiration = int(expires)
        now = int(time.time())
        if expiration <= now or expiration > now + 900:
            raise HTTPException(status_code=403, detail="Invalid or expired artifact share link")
        expected = hmac.new(
            share_key.encode("utf-8"),
            f"{artifact_id}\n{expires}".encode("utf-8"),
            "sha256",
        ).hexdigest()
        if not hmac.compare_digest(expected, sig):
            raise HTTPException(status_code=403, detail="Invalid or expired artifact share link")
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return _artifact_file(record, disposition="attachment")

    @router.post("/api/ops/telegram/send-document", dependencies=[Depends(require_privileged)])
    async def post_ops_telegram_send_document(body: TelegramArtifactSendRequest) -> dict[str, Any]:
        service = _get_artifact_service()
        record = service.get(body.artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        if record.status.value != "complete":
            raise HTTPException(status_code=409, detail="Artifact is not ready for delivery")
        artifact_path = service.store.resolve_path(record.id)
        if artifact_path is None:
            raise HTTPException(status_code=404, detail="Artifact file not found")
        return await ops_engine.send_telegram_document(
            artifact_path,
            filename=record.filename,
            artifact_id=record.id,
            caption=body.caption,
            intel_engine=intel_engine,
        )

    return router
