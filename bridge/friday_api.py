from __future__ import annotations

import asyncio
import base64
import copy
import hmac
import json
import math
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import urlsplit

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from brain_notes import SecondBrainStore
from personal_os import PersonalOSEngine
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
from compute_mesh import ComputeMeshStore
from friday_chat import get_chat_status, stream_friday_chat
from intel_engine import IntelEngine, check_resource_guard
from learning_engine import SelfLearningEngine
from live_telemetry import LiveTelemetryService, _now_wib_iso, _run_cli_path, probe_tailscale_nodes
from ops_engine import OpsEngine
from proactive_engine import ProactiveEngine
from snapshot_store import SnapshotStore
from vector_engine import VectorRecallEngine
from voice_engine import VOICE_CATALOG, synthesize_speech_with_meta, transcribe_audio
from web_intelligence import WebIntelligenceEngine, route_research_mode
from artifacts.models import ArtifactFormat, ArtifactSpec
from artifacts.renderers import ArtifactRenderError, ArtifactRendererUnavailable
from artifacts.service import ArtifactConversionError, ArtifactService, share_link_configured
from artifacts.store import ArtifactQuotaExceeded, ArtifactStore, ArtifactStoreError
from artifacts.validation import ArtifactValidationError


class ProtocolRequest(BaseModel):
    mode: str
    hours: float | None = Field(default=None, gt=0, le=8760)

    @field_validator("hours")
    @classmethod
    def validate_hours_finite(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("hours must be a finite number")
        return value


class NodeActionRequest(BaseModel):
    action: str
    target: str | None = None


class ForgetRequest(BaseModel):
    query: str = Field(min_length=1)


class LinkEdgeRequest(BaseModel):
    cause: str = Field(min_length=1)
    relation: str = Field(min_length=1)
    effect: str = Field(min_length=1)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


class SimRequest(BaseModel):
    scenario: str = Field(min_length=1)


class CouncilRequest(BaseModel):
    topic: str = Field(min_length=1)
    include_campus: bool = False
    include_graph: bool = False
    include_health: bool = False


class PocketDockPushRequest(BaseModel):
    tasks: list[dict[str, Any]]


class IntelCrawlRequest(BaseModel):
    categories: list[str] | None = None
    force: bool = False
    sync: bool = False


class IntelNodeStatusRequest(BaseModel):
    status: str = Field(min_length=1)


class IntelNodePinRequest(BaseModel):
    pinned: bool


class IntelNodeProtectionRequest(BaseModel):
    protected: bool
    reason: str = Field(default="", max_length=160)


class IntelNodeLifecycleRequest(BaseModel):
    lifecycle_class: str = Field(min_length=1, max_length=40)


class IntelCategoryProtectionRequest(BaseModel):
    protected: bool


class IntelCategoryLifecycleRequest(BaseModel):
    lifecycle_class: str = Field(min_length=1, max_length=40)


class IntelRollbackRequest(BaseModel):
    batch_id: str | None = None


class IntelSchedulerRequest(BaseModel):
    enabled: bool


class IntelWatchlistCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=140)
    kind: str = Field(default="topic")
    pattern: str = Field(min_length=1, max_length=200)
    threshold: float | None = None


class IntelToggleRequest(BaseModel):
    enabled: bool


class IntelCustomTopicRequest(BaseModel):
    topic: str = Field(min_length=2, max_length=160)
    category: str | None = None


class IntelSystemdTimerRequest(BaseModel):
    enabled: bool


class VoiceTtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=3000)
    lang: str = "auto"
    voice_id: str | None = None
    rate: float = Field(default=1.04, ge=0.75, le=1.5)


class ChatAttachmentItem(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    mime_type: str = Field(default="text/plain", max_length=120)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    text_content: str | None = Field(default=None, max_length=120_000)


class ChatMessageItem(BaseModel):
    role: str
    content: str = Field(default="", max_length=64000)

    @field_validator("role")
    @classmethod
    def validate_role(cls, value: str) -> str:
        if value not in {"user", "assistant"}:
            raise ValueError("role must be 'user' or 'assistant'")
        return value


class ChatStreamRequest(BaseModel):
    messages: list[ChatMessageItem] = Field(min_length=1, max_length=120)
    include_memory: bool = True
    include_pulse: bool = True
    include_graph: bool = True
    include_tasks: bool = True
    voice_mode: bool = False
    session_id: str | None = Field(default=None, max_length=80)
    model: str | None = Field(default=None, max_length=120)
    attachments: list[ChatAttachmentItem] = Field(default_factory=list, max_length=6)


class BomTargetBudgetRequest(BaseModel):
    target_price_idr: int = Field(ge=0, le=500_000_000)


class BrainFolderRequest(BaseModel):
    path: str = Field(min_length=1, max_length=400)
    label: str | None = Field(default=None, max_length=80)


class BrainUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=160)
    content: str | None = Field(default=None, max_length=250_000)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    folder_label: str = Field(default="Uploads & Kuliah", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=12)


class ChatThreadUpsertRequest(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(default="New conversation", max_length=120)
    updatedAt: int = Field(default=0)
    messages: list[dict[str, Any]] = Field(default_factory=list)


class ChatThreadsSyncRequest(BaseModel):
    threads: list[ChatThreadUpsertRequest] = Field(default_factory=list)


class AoiPreferencesUpdateRequest(BaseModel):
    voice_preset: str | None = Field(default=None, max_length=80)
    voice_lang: str | None = Field(default=None, max_length=16)
    voice_rate: float | None = Field(default=None, ge=0.75, le=1.5)
    auto_speak: bool | None = None
    ai_model: str | None = Field(default=None, max_length=120)


class QuickDropCreateRequest(BaseModel):
    content: str = Field(default="", max_length=40_000)
    title: str = Field(default="", max_length=120)
    kind: str = Field(default="text")
    source_device: str = Field(default="web", max_length=40)
    file_name: str | None = Field(default=None, max_length=160)
    mime_type: str | None = Field(default=None, max_length=100)
    data_base64: str | None = Field(default=None, max_length=8_500_000)
    pin_to_brain: bool = False


class KulonDraftSaveRequest(BaseModel):
    filename: str | None = Field(default=None, max_length=120)
    course: str = Field(default="UNDIRA", max_length=120)
    title: str = Field(min_length=1, max_length=160)
    message: str = Field(min_length=1, max_length=60_000)
    lecturer: str = Field(default="", max_length=120)
    prompt: str = Field(default="", max_length=4_000)
    subject: str = Field(default="", max_length=200)
    url: str = Field(default="", max_length=500)


class TelegramSendRequest(BaseModel):
    text: str | None = Field(default=None, max_length=4_000)
    kind: str = Field(default="custom")  # custom | morning_brief | bom | kulon


class TelegramArtifactSendRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str = Field(pattern=r"^[A-Za-z0-9_-]{24}$")
    caption: str | None = Field(default=None, max_length=1_000)


class LearningCandidateDecisionRequest(BaseModel):
    decision: str = Field(min_length=1, max_length=20)


class ReflexionCreateRequest(BaseModel):
    symptom: str = Field(default="", max_length=260)
    root_cause: str = Field(default="", max_length=260)
    preventive_rule: str = Field(min_length=3, max_length=280)
    trigger_keywords: list[str] | None = None


class PredictionCreateRequest(BaseModel):
    claim: str = Field(min_length=5, max_length=280)
    domain: str = Field(default="general", max_length=32)
    probability: float = Field(default=0.7, ge=0.05, le=0.95)
    due_date: str = Field(default="", max_length=32)
    causal_cause: str = Field(default="", max_length=80)
    causal_effect: str = Field(default="", max_length=80)


class PredictionResolveRequest(BaseModel):
    outcome: str = Field(min_length=1, max_length=20)
    note: str = Field(default="", max_length=240)


class SkillCrystallizeRequest(BaseModel):
    topic: str | None = Field(default=None, max_length=120)


class PersonalFactCreateRequest(BaseModel):
    fact: str = Field(min_length=6, max_length=280)
    category: str = Field(default="context", max_length=24)
    evidence: str = Field(default="manual", max_length=120)


class OcrExtractRequest(BaseModel):
    data_base64: str = Field(min_length=8)
    mime_type: str = Field(default="image/png", max_length=80)
    filename: str = Field(default="upload.png", max_length=160)


class AlertRuleCreateRequest(BaseModel):
    label: str = Field(min_length=3, max_length=120)
    kind: str = Field(min_length=3, max_length=40)
    target: str = Field(default="", max_length=60)
    operator: str = Field(default="lte", max_length=8)
    threshold: float = Field(default=0.0)
    cooldown_minutes: int = Field(default=180, ge=10, le=10080)


class AlertEvaluateRequest(BaseModel):
    notify_telegram: bool = True


class KulonAutoDraftRequest(BaseModel):
    course: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=160)
    prompt: str = Field(default="", max_length=4000)
    lecturer: str = Field(default="", max_length=120)
    filename: str = Field(default="", max_length=120)


class CalendarEventCreateRequest(BaseModel):
    title: str = Field(min_length=2, max_length=160)
    start_iso: str = Field(min_length=8, max_length=40)
    end_iso: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=500)


class PodcastGenerateRequest(BaseModel):
    send_to_telegram: bool = True


class UrlDigestRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    send_to_telegram: bool = False


class ClipboardSetRequest(BaseModel):
    text: str = Field(default="", max_length=20_000)
    device: str = Field(default="web", max_length=40)


class DeepResearchRequest(BaseModel):
    topic: str = Field(min_length=4, max_length=200)


class WeeklyWrappedRequest(BaseModel):
    send_to_telegram: bool = True


class WebSearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=280)
    category: str = Field(default="general", max_length=32)
    locale: str = Field(default="auto", max_length=12)
    limit: int = Field(default=8, ge=1, le=15)
    domain_filter: str = Field(default="", max_length=120)
    exclude_domains: list[str] = Field(default_factory=list, max_length=10)
    force_refresh: bool = False


class WebFetchRequest(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    force_refresh: bool = False
    allow_browser_escalation: bool = True


class WebResearchRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=240)
    category: str = Field(default="general", max_length=32)
    max_queries: int = Field(default=3, ge=1, le=4)
    max_pages: int = Field(default=3, ge=1, le=6)
    session_id: str | None = Field(default=None, max_length=64)
    assimilate: bool = True


class ArtifactCreateRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=256)
    turn_id: str = Field(min_length=1, max_length=256)
    spec: ArtifactSpec


class ArtifactReviseRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=256)
    spec: ArtifactSpec


class ArtifactConvertRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=256)
    target_format: ArtifactFormat


class ArtifactRequestSizeLimitMiddleware:
    """Bounds JSON artifact requests before FastAPI buffers or parses them."""

    def __init__(self, app, *, max_body_bytes: int = 8_000_000) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") != "POST"
            or not (scope.get("path") == "/api/artifacts" or scope.get("path", "").startswith("/api/artifacts/"))
        ):
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                if int(raw_length) > self.max_body_bytes:
                    await self._too_large(send)
                    return
            except ValueError:
                await self._too_large(send)
                return

        messages = []
        body_size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body_size += len(message.get("body", b""))
            if body_size > self.max_body_bytes:
                await self._too_large(send)
                return
            messages.append(message)
            if not message.get("more_body", False):
                break

        message_index = 0

        async def replay_receive():
            nonlocal message_index
            if message_index < len(messages):
                message = messages[message_index]
                message_index += 1
                return message
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def _too_large(send) -> None:
        payload = b'{"detail":"Artifact request body exceeds the 8 MB limit"}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(payload)).encode())],
            }
        )
        await send({"type": "http.response.body", "body": payload})


def _sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _sanitize_json_value(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, list):
        return [_sanitize_json_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _sanitize_json_value(v) for k, v in value.items()}
    return value


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def create_app(
    workspace_dir: Path | str | None = None,
    live_mode: bool | None = None,
    pocketdock_url: str | None = None,
    pocketdock_key: str | None = None,
    api_token: str | None = None,
    dist_dir: Path | str | None = None,
    artifact_service: ArtifactService | None = None,
) -> FastAPI:
    resolved_workspace = Path(
        workspace_dir
        if workspace_dir is not None
        else (
            os.getenv("FRIDAY_WORKSPACE")
            or os.getenv("FRIDAY_WORKSPACE_DIR")
            or "/run/media/bleu/DATA/dev/cobaopenclaw/friday-suite"
        )
    )
    resolved_live = live_mode if live_mode is not None else _env_bool("FRIDAY_LIVE_MODE", False)
    resolved_pd_url = (
        pocketdock_url
        if pocketdock_url is not None
        else os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880")
    ).rstrip("/")
    resolved_pd_key = (
        pocketdock_key if pocketdock_key is not None else os.getenv("POCKETDOCK_API_KEY", "")
    )
    resolved_token = api_token if api_token is not None else os.getenv("FRIDAY_API_TOKEN", "")
    resolved_dist_raw = (
        dist_dir if dist_dir is not None else os.getenv("FRIDAY_DIST_DIR", "../dist")
    )
    if resolved_dist_raw:
        dist_candidate = Path(resolved_dist_raw)
        if not dist_candidate.is_absolute():
            cwd_candidate = (Path.cwd() / dist_candidate).resolve()
            file_candidate = (Path(__file__).resolve().parent / dist_candidate).resolve()
            resolved_dist: Path | None = (
                cwd_candidate if (cwd_candidate / "index.html").is_file() else file_candidate
            )
        else:
            resolved_dist = dist_candidate.resolve()
    else:
        resolved_dist = None

    store = SnapshotStore(workspace_dir=resolved_workspace, live_mode=resolved_live)
    telemetry_service = LiveTelemetryService(workspace_dir=resolved_workspace)
    intel_engine = IntelEngine(workspace_dir=resolved_workspace, auto_init=False)
    second_brain = SecondBrainStore(workspace_dir=resolved_workspace, auto_init=False)
    ops_engine = OpsEngine(workspace_dir=resolved_workspace, auto_init=False)
    proactive_engine = ProactiveEngine(workspace_dir=resolved_workspace, auto_init=False)
    learning_engine = SelfLearningEngine(workspace_dir=resolved_workspace, auto_init=False)
    vector_engine = VectorRecallEngine(workspace_dir=resolved_workspace, auto_init=False)
    compute_mesh = ComputeMeshStore(workspace_dir=resolved_workspace, auto_init=False)
    personal_os = PersonalOSEngine(workspace_dir=resolved_workspace, auto_init=False)
    web_intel = WebIntelligenceEngine(workspace_dir=resolved_workspace, auto_init=False)

    app = FastAPI(title="AOI Bridge", version="0.1.0")
    app.add_middleware(ArtifactRequestSizeLimitMiddleware)
    app.state.artifact_service = artifact_service

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": _sanitize_json_value(jsonable_encoder(exc.errors()))},
        )

    async def require_auth(authorization: str | None = Header(default=None)) -> None:
        if not resolved_token:
            return
        expected = f"Bearer {resolved_token}"
        if not authorization or not hmac.compare_digest(
            authorization.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            raise HTTPException(status_code=401, detail="Unauthorized")

    async def require_private_artifact_auth(authorization: str | None = Header(default=None)) -> None:
        if not resolved_token:
            raise HTTPException(
                status_code=503,
                detail="FRIDAY_API_TOKEN must be configured for private artifact and Telegram delivery routes",
            )
        await require_auth(authorization)

    def _get_artifact_service() -> ArtifactService:
        current = app.state.artifact_service
        if current is None:
            try:
                current = ArtifactService(ArtifactStore.from_environment())
            except (OSError, ValueError, ArtifactStoreError) as exc:
                raise HTTPException(status_code=503, detail="Artifact storage is unavailable") from exc
            app.state.artifact_service = current
        return current

    def _artifact_error(exc: Exception) -> HTTPException:
        if isinstance(exc, KeyError):
            return HTTPException(status_code=404, detail="Artifact not found")
        if isinstance(exc, ArtifactRendererUnavailable):
            return HTTPException(status_code=503, detail=str(exc))
        if isinstance(exc, ArtifactQuotaExceeded):
            return HTTPException(status_code=507, detail=str(exc))
        if isinstance(exc, (ArtifactValidationError, ArtifactRenderError, ArtifactConversionError, ValueError)):
            return HTTPException(status_code=422, detail=str(exc))
        if isinstance(exc, ArtifactStoreError):
            return HTTPException(status_code=507, detail="Artifact storage could not save this file")
        return HTTPException(status_code=503, detail="Artifact service failed")

    def _artifact_file(record, *, disposition: str) -> FileResponse:
        service = _get_artifact_service()
        path = service.store.resolve_path(record.id)
        if path is None:
            raise HTTPException(status_code=404, detail="Artifact bytes are unavailable")
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
        }
        if disposition == "inline":
            headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        return FileResponse(
            path,
            media_type=record.mime_type,
            filename=record.filename,
            content_disposition_type=disposition,
            headers=headers,
        )

    @app.get("/api/artifacts/capabilities", dependencies=[Depends(require_private_artifact_auth)])
    async def get_artifact_capabilities() -> dict[str, Any]:
        return jsonable_encoder(_get_artifact_service().capabilities())

    @app.post("/api/artifacts", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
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

    @app.get("/api/artifacts/{artifact_id}", dependencies=[Depends(require_private_artifact_auth)])
    async def get_artifact_metadata(artifact_id: str) -> dict[str, Any]:
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return jsonable_encoder(record)

    @app.get("/api/artifacts/{artifact_id}/download", dependencies=[Depends(require_private_artifact_auth)])
    async def download_artifact(artifact_id: str) -> FileResponse:
        record = _get_artifact_service().get(artifact_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        return _artifact_file(record, disposition="attachment")

    @app.get("/api/artifacts/{artifact_id}/preview", dependencies=[Depends(require_private_artifact_auth)])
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

    @app.post("/api/artifacts/{artifact_id}/revise", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
    async def revise_artifact(artifact_id: str, body: ArtifactReviseRequest) -> dict[str, Any]:
        try:
            service = _get_artifact_service()
            record = await asyncio.to_thread(service.revise, artifact_id, body.spec, turn_id=body.turn_id)
        except Exception as exc:
            raise _artifact_error(exc) from exc
        return jsonable_encoder(record)

    @app.post("/api/artifacts/{artifact_id}/convert", status_code=201, dependencies=[Depends(require_private_artifact_auth)])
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

    @app.post("/api/artifacts/{artifact_id}/share-link", dependencies=[Depends(require_private_artifact_auth)])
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

    @app.get("/api/artifacts/{artifact_id}/shared-download")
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

    def _pd_headers() -> dict[str, str]:
        return {"X-API-Key": resolved_pd_key} if resolved_pd_key else {}

    async def _check_pocketdock_reachable() -> bool:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{resolved_pd_url}/api/v1/health", headers=_pd_headers())
                return resp.status_code == 200
        except httpx.RequestError:
            return False

    @app.get("/api/chat/status")
    async def get_friday_chat_status(
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> dict[str, Any]:
        return await get_chat_status(
            store=store,
            override_url=x_friday_provider_url,
            override_key=x_friday_provider_key,
            override_model=x_friday_model,
        )

    @app.post("/api/chat/stream", dependencies=[Depends(require_auth)])
    async def post_friday_chat_stream(
        body: ChatStreamRequest,
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> StreamingResponse:
        serialized = [{"role": m.role, "content": m.content} for m in body.messages]
        attachments_payload = [a.model_dump() for a in body.attachments]
        conversation_id = body.session_id or uuid.uuid4().hex
        turn_id = uuid.uuid4().hex
        if not any(m["content"].strip() for m in serialized) and not attachments_payload:
            raise HTTPException(status_code=422, detail="Message content or attachment is required")

        async def _event_gen() -> AsyncIterator[str]:
            async for event_name, payload in stream_friday_chat(
                store=store,
                messages=serialized,
                include_memory=body.include_memory,
                include_pulse=body.include_pulse,
                include_graph=body.include_graph,
                include_tasks=body.include_tasks,
                voice_mode=body.voice_mode,
                session_id=body.session_id,
                override_url=x_friday_provider_url,
                override_key=x_friday_provider_key,
                override_model=body.model or x_friday_model,
                attachments=attachments_payload,
                vector_engine=vector_engine if resolved_live else None,
                artifact_service=_get_artifact_service if resolved_token else None,
                conversation_id=conversation_id,
                turn_id=turn_id,
            ):
                payload.setdefault("turn_id", turn_id)
                yield _sse_event(event_name, payload)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        return {
            "ok": True,
            "mode": "live" if resolved_live else "snapshot",
            "workspace": str(resolved_workspace),
            "db_ok": store.check_db_ok(),
            "pocketdock_reachable": await _check_pocketdock_reachable(),
            "auth_required": bool(resolved_token),
        }

    @app.get("/api/pulse")
    async def get_pulse() -> dict[str, Any]:
        return {
            "mood": store.get_mood(),
            "protocol": store.get_protocol(),
            "profile": store.get_profile(),
            "campus": store.get_campus() or telemetry_service.radar_cache.get("campus"),
            "gaming": store.get_gaming() or telemetry_service.radar_cache.get("gaming"),
            "github": store.get_github() or telemetry_service.radar_cache.get("github"),
            "journey": store.get_journey(),
        }

    @app.get("/api/telemetry/live")
    async def get_live_telemetry(force: bool = Query(default=False)) -> dict[str, Any]:
        return await telemetry_service.get_live_snapshot(DEFAULT_NODES, force=force)

    @app.get("/api/radar/status")
    async def get_radar_status() -> dict[str, Any]:
        return telemetry_service.radar_cache

    @app.post("/api/radar/sync", dependencies=[Depends(require_auth)])
    async def post_radar_sync() -> dict[str, Any]:
        return await telemetry_service.sync_radar(force=True)

    @app.post("/api/doctor/heal", dependencies=[Depends(require_auth)])
    async def post_doctor_heal() -> dict[str, Any]:
        return await telemetry_service.heal_doctor()

    @app.post("/api/protocol", dependencies=[Depends(require_auth)])
    async def post_protocol(body: ProtocolRequest) -> dict[str, Any]:
        if body.mode not in ALLOWED_PROTOCOLS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid protocol mode '{body.mode}'. Allowed: {sorted(ALLOWED_PROTOCOLS)}",
            )
        if not resolved_live:
            proto = store.set_protocol_overlay(body.mode, hours=body.hours)
            return {"ok": True, "protocol": proto}

        rc, stdout, stderr = await run_protocol(body.mode, hours=body.hours)
        if rc != 0:
            detail = stderr or stdout or f"friday-protocol failed with exit code {rc}"
            raise HTTPException(status_code=502, detail=detail)

        cli_proto: dict[str, Any] | None = None
        if stdout:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict) and parsed.get("mode"):
                    cli_proto = parsed
            except json.JSONDecodeError:
                pass
        if cli_proto is None:
            queried = await run_cli_json(["friday-protocol", "--json"])
            if isinstance(queried, dict) and queried.get("mode"):
                cli_proto = queried

        proto = cli_proto if cli_proto is not None else store.get_protocol()
        return {"ok": True, "protocol": proto}

    @app.get("/api/nodes")
    async def get_nodes() -> dict[str, Any]:
        nodes = await probe_tailscale_nodes(DEFAULT_NODES)
        sentinel: dict[str, Any] = {
            "ssh_failed_count": 0,
            "listening_ports": [18789, 18880, 18890],
            "alerts": [],
            "source": "tailscale" if any(n.get("last_seen") for n in nodes) else "snapshot",
        }
        if resolved_live:
            live_sentinel = await run_sentinel()
            if isinstance(live_sentinel, dict):
                if isinstance(live_sentinel.get("nodes"), list):
                    nodes = live_sentinel["nodes"]
                sentinel = {
                    "ssh_failed_count": int(live_sentinel.get("ssh_failed_count", 0)),
                    "listening_ports": list(live_sentinel.get("listening_ports", [])),
                    "alerts": list(live_sentinel.get("alerts", [])),
                    "source": "live",
                }
        return {"nodes": nodes, "sentinel": sentinel}

    @app.post("/api/nodes/{name}/action", dependencies=[Depends(require_auth)])
    async def post_node_action(name: str, body: NodeActionRequest) -> dict[str, Any]:
        try:
            validate_node_action(name, body.action, body.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not resolved_live:
            return {
                "ok": True,
                "node": name,
                "action": body.action,
                "output": {
                    "preview": True,
                    "target": body.target,
                    "status": f"Simulated {body.action} on {name} (snapshot mode)",
                },
            }

        output = await run_node_action(name, body.action, body.target)
        ok = True
        if isinstance(output, dict) and "returncode" in output:
            ok = output["returncode"] == 0
        return {"ok": ok, "node": name, "action": body.action, "output": output}

    @app.get("/api/memory/graph")
    async def get_memory_graph(q: str = Query(default="")) -> dict[str, Any]:
        payload = store.get_memory_graph(q=q)
        payload["intel_nodes"] = intel_engine.list_nodes(query=q, limit=None) if intel_engine.db_path.is_file() else []
        payload["notes"] = second_brain.list_notes(query=q, limit=None) if second_brain.db_path.is_file() else []
        return payload

    @app.get("/api/intel/status")
    async def get_intel_status() -> dict[str, Any]:
        return intel_engine.get_status_snapshot()

    def validate_intel_date(value: str | None, field_name: str) -> None:
        if value is None:
            return
        try:
            datetime.strptime(value, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"{field_name} must be YYYY-MM-DD") from exc

    @app.get("/api/intel/statistics")
    async def get_intel_statistics() -> dict[str, Any]:
        return intel_engine.get_knowledge_statistics()

    @app.get("/api/intel/coverage")
    async def get_intel_coverage() -> dict[str, Any]:
        return intel_engine.get_knowledge_coverage()

    @app.get("/api/intel/nodes")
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

    @app.get("/api/intel/nodes/{node_id}")
    async def get_intel_node(node_id: int, include_archived: bool = Query(default=False)) -> dict[str, Any]:
        node = intel_engine.get_node(node_id, include_archived=include_archived)
        if node is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"node": node}

    @app.get("/api/intel/nodes/{node_id}/dependencies")
    async def get_intel_node_dependencies(node_id: int) -> dict[str, Any]:
        dependencies = intel_engine.get_knowledge_dependencies(node_id)
        if dependencies is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return dependencies

    @app.get("/api/intel/articles", dependencies=[Depends(require_auth)])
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

    @app.get("/api/intel/aggregate")
    async def get_intel_aggregate(category: str | None = Query(default=None, max_length=80)) -> dict[str, Any]:
        try:
            return intel_engine.aggregate_intel_by_topic(category=category)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/intel/timeline")
    async def get_intel_timeline(
        bucket: str = Query(default="month", pattern="^(day|week|month)$"),
        since: str | None = Query(default=None, max_length=10),
        until: str | None = Query(default=None, max_length=10),
    ) -> dict[str, Any]:
        validate_intel_date(since, "since")
        validate_intel_date(until, "until")
        return intel_engine.get_intel_timeline(bucket=bucket, since=since, until=until)

    @app.get("/api/intel/collection-summary")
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

    @app.get("/api/intel/usage", dependencies=[Depends(require_auth)])
    async def get_intel_usage(days: int = Query(default=30, ge=1, le=90)) -> dict[str, Any]:
        return intel_engine.get_knowledge_usage(days=days)

    @app.get("/api/intel/retention-candidates", dependencies=[Depends(require_auth)])
    async def get_intel_retention_candidates(limit: int = Query(default=50, ge=1, le=100)) -> dict[str, Any]:
        return intel_engine.review_retention_candidates(limit=limit)

    @app.get("/api/intel/markets")
    async def get_intel_markets(force: bool = Query(default=False)) -> dict[str, Any]:
        return await intel_engine.get_live_markets(force=force)

    @app.get("/api/intel/progress")
    async def get_intel_progress() -> dict[str, Any]:
        return {
            **intel_engine.live_progress,
            "guard": check_resource_guard(),
            "checked_at": _now_wib_iso(),
        }

    @app.post("/api/intel/crawl", dependencies=[Depends(require_auth)])
    async def post_intel_crawl(body: IntelCrawlRequest | None = None) -> dict[str, Any]:
        req = body or IntelCrawlRequest()
        if req.sync:
            return await intel_engine.run_autonomous_cycle(categories=req.categories, force=req.force)
        if intel_engine.live_progress["state"] in {"preflight", "crawling", "synthesizing", "consolidating"}:
            return {"ok": True, "started": False, "progress": dict(intel_engine.live_progress)}
        asyncio.create_task(intel_engine.run_autonomous_cycle(categories=req.categories, force=req.force))
        return {"ok": True, "started": True, "progress": dict(intel_engine.live_progress)}

    @app.post("/api/intel/nodes/{node_id}/status", dependencies=[Depends(require_auth)])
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

    @app.post("/api/intel/nodes/{node_id}/archive", dependencies=[Depends(require_auth)])
    async def post_intel_node_archive(node_id: int) -> dict[str, Any]:
        updated = intel_engine.archive_node(node_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated, "permanent_deletion": False}

    @app.post("/api/intel/nodes/{node_id}/restore", dependencies=[Depends(require_auth)])
    async def post_intel_node_restore(node_id: int) -> dict[str, Any]:
        updated = intel_engine.restore_archived_node(node_id)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated, "reindex_required": True}

    @app.post("/api/intel/nodes/{node_id}/pin", dependencies=[Depends(require_auth)])
    async def post_intel_node_pin(node_id: int, body: IntelNodePinRequest) -> dict[str, Any]:
        updated = intel_engine.set_node_pin(node_id, body.pinned)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @app.post("/api/intel/nodes/{node_id}/protection", dependencies=[Depends(require_auth)])
    async def post_intel_node_protection(node_id: int, body: IntelNodeProtectionRequest) -> dict[str, Any]:
        updated = intel_engine.set_node_protection(node_id, body.protected, body.reason)
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @app.post("/api/intel/nodes/{node_id}/lifecycle", dependencies=[Depends(require_auth)])
    async def post_intel_node_lifecycle(node_id: int, body: IntelNodeLifecycleRequest) -> dict[str, Any]:
        try:
            updated = intel_engine.set_node_lifecycle_class(node_id, body.lifecycle_class)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Canonical node not found")
        return {"ok": True, "node": updated}

    @app.post("/api/intel/categories/{category}/protection", dependencies=[Depends(require_auth)])
    async def post_intel_category_protection(category: str, body: IntelCategoryProtectionRequest) -> dict[str, Any]:
        try:
            policy = intel_engine.set_category_protection(category, body.protected)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "policy": policy}

    @app.post("/api/intel/categories/{category}/lifecycle", dependencies=[Depends(require_auth)])
    async def post_intel_category_lifecycle(category: str, body: IntelCategoryLifecycleRequest) -> dict[str, Any]:
        try:
            policy = intel_engine.set_category_lifecycle_class(category, body.lifecycle_class)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"ok": True, "policy": policy}

    @app.post("/api/intel/rollback", dependencies=[Depends(require_auth)])
    async def post_intel_rollback(body: IntelRollbackRequest | None = None) -> dict[str, Any]:
        req = body or IntelRollbackRequest()
        return intel_engine.rollback_batch(req.batch_id)

    @app.post("/api/intel/maintain", dependencies=[Depends(require_auth)])
    async def post_intel_maintain() -> dict[str, Any]:
        return intel_engine.maintain_database()

    @app.post("/api/intel/scheduler", dependencies=[Depends(require_auth)])
    async def post_intel_scheduler(body: IntelSchedulerRequest) -> dict[str, Any]:
        enabled = intel_engine.toggle_auto_scheduler(body.enabled)
        return {"ok": True, "auto_scheduler": enabled}

    @app.post("/api/intel/crawl-topic", dependencies=[Depends(require_auth)])
    async def post_intel_crawl_topic(body: IntelCustomTopicRequest) -> dict[str, Any]:
        return await intel_engine.crawl_custom_topic(body.topic, body.category)

    @app.get("/api/intel/digest")
    async def get_intel_digest() -> dict[str, Any]:
        return {"ok": True, "digest": intel_engine.get_daily_digest(force=False)}

    @app.post("/api/intel/digest", dependencies=[Depends(require_auth)])
    async def post_intel_digest_refresh() -> dict[str, Any]:
        return {"ok": True, "digest": intel_engine.get_daily_digest(force=True)}

    @app.get("/api/intel/bom")
    async def get_intel_bom() -> dict[str, Any]:
        return {"ok": True, "targets": intel_engine.refresh_hardware_targets()}

    @app.post("/api/intel/bom/refresh", dependencies=[Depends(require_auth)])
    async def post_intel_bom_refresh() -> dict[str, Any]:
        return {"ok": True, "targets": await intel_engine.sniper_refresh_hardware_targets()}

    @app.post("/api/intel/bom/{bom_id}/target", dependencies=[Depends(require_auth)])
    async def post_intel_bom_target(bom_id: str, body: BomTargetBudgetRequest) -> dict[str, Any]:
        updated = intel_engine.update_hardware_target_budget(bom_id, body.target_price_idr)
        if updated is None:
            raise HTTPException(status_code=404, detail="Hardware target not found")
        return {"ok": True, "target": updated}

    @app.get("/api/intel/morning-brief")
    async def get_intel_morning_brief() -> dict[str, Any]:
        campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
        return {"ok": True, "brief": intel_engine.generate_morning_brief(campus_data=campus, force=False)}

    @app.post("/api/intel/morning-brief", dependencies=[Depends(require_auth)])
    async def post_intel_morning_brief() -> dict[str, Any]:
        campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
        return {"ok": True, "brief": intel_engine.generate_morning_brief(campus_data=campus, force=True, notify=True)}

    @app.post("/api/intel/alerts/ack-all", dependencies=[Depends(require_auth)])
    async def post_intel_alerts_ack_all() -> dict[str, Any]:
        return {"ok": True, "acknowledged": intel_engine.ack_alert(None)}

    @app.post("/api/intel/alerts/{alert_id}/ack", dependencies=[Depends(require_auth)])
    async def post_intel_alert_ack(alert_id: int) -> dict[str, Any]:
        return {"ok": True, "acknowledged": intel_engine.ack_alert(alert_id)}

    @app.get("/api/brain/notes")
    async def get_brain_notes(q: str = Query(default="")) -> dict[str, Any]:
        if q.strip():
            return {"ok": True, "notes": second_brain.list_notes(query=q, limit=None), "folders": second_brain.list_folders()}
        return second_brain.get_status()

    @app.post("/api/brain/sync", dependencies=[Depends(require_auth)])
    async def post_brain_sync() -> dict[str, Any]:
        res = second_brain.sync_folders()
        return {"ok": True, **res, **second_brain.get_status()}

    @app.post("/api/brain/folders", dependencies=[Depends(require_auth)])
    async def post_brain_folder(body: BrainFolderRequest) -> dict[str, Any]:
        try:
            res = second_brain.add_folder(body.path, label=body.label)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**res, **second_brain.get_status()}

    @app.post("/api/brain/notes/upload", dependencies=[Depends(require_auth)])
    async def post_brain_note_upload(body: BrainUploadRequest) -> dict[str, Any]:
        raw_bytes = b""
        if body.data_base64:
            b64 = body.data_base64.split(",", 1)[1] if body.data_base64.startswith("data:") else body.data_base64
            try:
                raw_bytes = base64.b64decode(b64, validate=False)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
        elif body.content is not None:
            raw_bytes = body.content.encode("utf-8")
        else:
            raise HTTPException(status_code=422, detail="Either content or data_base64 is required")
        try:
            note = second_brain.ingest_uploaded_file(
                body.filename,
                raw_bytes,
                folder_label=body.folder_label,
                extra_tags=body.tags,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "note": note}

    @app.delete("/api/brain/notes/{note_id}", dependencies=[Depends(require_auth)])
    async def delete_brain_note(note_id: int) -> dict[str, Any]:
        return {"ok": second_brain.delete_note(note_id)}

    @app.post("/api/intel/nodes/{node_id}/link-edge", dependencies=[Depends(require_auth)])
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

    @app.get("/api/intel/scheduler/systemd")
    async def get_intel_systemd_status() -> dict[str, Any]:
        return {"ok": True, **intel_engine.get_systemd_timer_status()}

    @app.post("/api/intel/scheduler/systemd", dependencies=[Depends(require_auth)])
    async def post_intel_systemd_toggle(body: IntelSystemdTimerRequest) -> dict[str, Any]:
        return {"ok": True, **intel_engine.set_systemd_timer(body.enabled)}

    @app.post("/api/intel/watchlists", dependencies=[Depends(require_auth)])
    async def post_intel_watchlist(body: IntelWatchlistCreateRequest) -> dict[str, Any]:
        wl = intel_engine.add_watchlist(body.label, body.kind, body.pattern, body.threshold)
        return {"ok": True, "watchlist": wl}

    @app.post("/api/intel/watchlists/{wl_id}/toggle", dependencies=[Depends(require_auth)])
    async def post_intel_watchlist_toggle(wl_id: str, body: IntelToggleRequest) -> dict[str, Any]:
        wl = intel_engine.toggle_watchlist(wl_id, body.enabled)
        if wl is None:
            raise HTTPException(status_code=404, detail="Watchlist not found")
        return {"ok": True, "watchlist": wl}

    @app.post("/api/intel/cli/{cli_name}/run", dependencies=[Depends(require_auth)])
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

    @app.post("/api/memory/forget", dependencies=[Depends(require_auth)])
    async def post_memory_forget(body: ForgetRequest) -> dict[str, Any]:
        if not resolved_live:
            removed = store.forget_overlay(body.query)
            return {"ok": True, "removed": removed}
        removed = await run_learn_forget(body.query)
        return {"ok": True, "removed": removed}

    @app.post("/api/memory/link", dependencies=[Depends(require_auth)])
    async def post_memory_link(body: LinkEdgeRequest) -> dict[str, Any]:
        if not resolved_live:
            edge = store.link_overlay(
                cause=body.cause,
                relation=body.relation,
                effect=body.effect,
                confidence=body.confidence,
            )
            return {"ok": True, "edge": edge}

        edge = await run_graph_link(body.cause, body.relation, body.effect, body.confidence)
        if edge is None:
            raise HTTPException(
                status_code=502,
                detail="friday-graph link failed in live mode",
            )
        return {"ok": True, "edge": edge}

    @app.post("/api/sim", dependencies=[Depends(require_auth)])
    async def post_sim(body: SimRequest) -> StreamingResponse:
        async def event_stream() -> AsyncIterator[str]:
            if resolved_live:
                chains = await run_graph_predict(body.scenario)
                if not chains:
                    chains = store.predict_chain(body.scenario)
            else:
                chains = store.predict_chain(body.scenario)

            matched_count = sum(len(c.get("chain", [])) for c in chains)
            model_name = "friday-sim-live" if resolved_live else "local-bfs-preview"

            yield _sse_event(
                "telemetry",
                {
                    "scenario": body.scenario,
                    "matched_count": matched_count,
                    "model": model_name,
                },
            )
            yield _sse_event("cascade", {"chains": chains})

            if resolved_live:
                sim_out = await run_sim(body.scenario)
                if sim_out is not None:
                    yield _sse_event(
                        "response",
                        {
                            "scenario": body.scenario,
                            "model": str(sim_out.get("model", model_name)),
                            "friday_response": str(sim_out.get("friday_response", "")),
                            "preview": False,
                        },
                    )
                    return

            if chains:
                summary_lines = [
                    f"- {step['from']} --[{step['relation']}]--> {step['to']} (conf {step['confidence']})"
                    for item in chains
                    for step in item["chain"]
                ]
                preview_text = (
                    f"[LOCAL PREVIEW] Domino trace for '{body.scenario}' across "
                    f"{matched_count} causal link(s):\n" + "\n".join(summary_lines)
                )
            else:
                preview_text = (
                    f"[LOCAL PREVIEW] No direct causal edges matched '{body.scenario}' in local snapshot."
                )

            yield _sse_event(
                "response",
                {
                    "scenario": body.scenario,
                    "model": model_name,
                    "friday_response": preview_text,
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.post("/api/council", dependencies=[Depends(require_auth)])
    async def post_council(body: CouncilRequest) -> StreamingResponse:
        context_parts: list[str] = []
        if body.include_campus:
            campus = store.get_campus()
            context_parts.append(
                f"Campus: {json.dumps(campus)}" if campus else "Campus: no cached campus data"
            )
        if body.include_graph:
            graph = store.get_memory_graph(q=body.topic)
            context_parts.append(
                f"Graph: {len(graph['rules'])} rules, {len(graph['edges'])} edges"
            )
        if body.include_health:
            profile = store.get_profile()
            metrics = (profile or {}).get("user", {}).get("metrics", {})
            context_parts.append(f"Health/Profile: {json.dumps(metrics)}")

        full_topic = body.topic if not context_parts else f"{body.topic}\n\nContext:\n" + "\n".join(context_parts)

        async def event_stream() -> AsyncIterator[str]:
            if resolved_live:
                models = await run_verify_arbitrage()
                if not models:
                    models = [
                        {"id": "architect-live", "status": "ready", "latency_ms": 120},
                        {"id": "skeptic-live", "status": "ready", "latency_ms": 145},
                        {"id": "friday-prime", "status": "ready", "latency_ms": 110},
                    ]
                yield _sse_event("models", {"models": models})

                council_out = await run_council(full_topic)
                if isinstance(council_out, dict):
                    for key, ev in (
                        ("architect", "architect"),
                        ("red_team", "red_team"),
                        ("friday_prime_verdict", "verdict"),
                    ):
                        part = council_out.get(key, {})
                        yield _sse_event(
                            ev,
                            {
                                "model": str(part.get("model", ev)),
                                "latency_ms": int(part.get("latency_ms", 0)),
                                "response": str(part.get("response", "")),
                                "preview": False,
                            },
                        )
                    return

            yield _sse_event(
                "models",
                {
                    "models": [
                        {"id": "snapshot-architect", "status": "preview", "latency_ms": 12},
                        {"id": "snapshot-skeptic", "status": "preview", "latency_ms": 14},
                        {"id": "snapshot-friday-prime", "status": "preview", "latency_ms": 10},
                    ]
                },
            )
            ctx_note = f" (context: {', '.join(context_parts)})" if context_parts else ""
            yield _sse_event(
                "architect",
                {
                    "model": "snapshot-architect",
                    "latency_ms": 12,
                    "response": f"[LOCAL PREVIEW] Structural plan for '{body.topic}'{ctx_note}:\n- Define measurable success criteria\n- Isolate irreversible changes behind dry-run checks",
                    "preview": True,
                },
            )
            yield _sse_event(
                "red_team",
                {
                    "model": "snapshot-skeptic",
                    "latency_ms": 14,
                    "response": f"[LOCAL PREVIEW] Failure modes for '{body.topic}':\n- Watch for silent stale cache assumptions\n- Verify rollback path before execution",
                    "preview": True,
                },
            )
            yield _sse_event(
                "verdict",
                {
                    "model": "snapshot-friday-prime",
                    "latency_ms": 10,
                    "response": f"[LOCAL PREVIEW] Consensus verdict on '{body.topic}':\n1. Run preflight validation on target state\n2. Execute primary milestone with telemetry check",
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.get("/api/pocketdock/tasks")
    async def get_pocketdock_tasks() -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{resolved_pd_url}/api/v1/tasks", headers=_pd_headers())
                resp.raise_for_status()
                data = resp.json()
                tasks = data.get("tasks", data) if isinstance(data, dict) else data
                return {
                    "ok": True,
                    "reachable": True,
                    "tasks": tasks if isinstance(tasks, list) else [],
                }
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            fallback_tasks = (
                ops_engine.list_pocketdock_tasks()
                if resolved_live
                else store.list_ephemeral_tasks()
            )
            return {
                "ok": True,
                "reachable": False,
                "tasks": fallback_tasks,
            }

    @app.post("/api/pocketdock/push", dependencies=[Depends(require_auth)])
    async def post_pocketdock_push(body: PocketDockPushRequest) -> dict[str, Any]:
        try:
            normalized_tasks = store.normalize_ephemeral_tasks(body.tasks)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                push_resp = await client.post(
                    f"{resolved_pd_url}/api/v1/sync/push",
                    headers=_pd_headers(),
                    json={"tasks": normalized_tasks},
                )
                push_resp.raise_for_status()
                list_resp = await client.get(
                    f"{resolved_pd_url}/api/v1/tasks",
                    headers=_pd_headers(),
                )
                list_resp.raise_for_status()
                list_data = list_resp.json()
                tasks = list_data.get("tasks", list_data) if isinstance(list_data, dict) else list_data
                return {
                    "ok": True,
                    "reachable": True,
                    "applied": len(normalized_tasks),
                    "tasks": tasks if isinstance(tasks, list) else [],
                }
        except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
            try:
                if resolved_live:
                    applied, tasks = ops_engine.upsert_pocketdock_tasks(normalized_tasks)
                else:
                    applied, tasks = store.upsert_ephemeral_tasks(normalized_tasks)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            return {
                "ok": True,
                "reachable": False,
                "applied": applied,
                "tasks": tasks,
            }

    @app.get("/api/voice/voices")
    async def get_voice_catalog() -> dict[str, Any]:
        return {"ok": True, "voices": VOICE_CATALOG}

    @app.get("/api/ops/preferences")
    async def get_ops_preferences() -> dict[str, Any]:
        prefs = ops_engine.get_aoi_preferences()
        status = await get_chat_status(
            store=store,
            override_model=prefs.get("ai_model") or None,
        )
        oc = (status.get("engines") or {}).get("openclaw_gateway") or {}
        return {
            "ok": True,
            "preferences": prefs,
            "sync": {
                "openclaw_reachable": bool(oc.get("available")),
                "openclaw_url": str(oc.get("url") or ""),
                "active_engine": str(status.get("active_engine") or "snapshot"),
                "active_model": str(status.get("active_model") or "friday-local-brain"),
            },
        }

    @app.put("/api/ops/preferences", dependencies=[Depends(require_auth)])
    async def put_ops_preferences(body: AoiPreferencesUpdateRequest) -> dict[str, Any]:
        prefs = ops_engine.update_aoi_preferences(body.model_dump(exclude_none=True))
        status = await get_chat_status(
            store=store,
            override_model=prefs.get("ai_model") or None,
        )
        oc = (status.get("engines") or {}).get("openclaw_gateway") or {}
        return {
            "ok": True,
            "preferences": prefs,
            "sync": {
                "openclaw_reachable": bool(oc.get("available")),
                "openclaw_url": str(oc.get("url") or ""),
                "active_engine": str(status.get("active_engine") or "snapshot"),
                "active_model": str(status.get("active_model") or "friday-local-brain"),
            },
        }

    # ── Chat Thread Cloud Sync (SQLite on VPS, with localStorage fallback) ────

    @app.get("/api/chat/threads")
    async def get_chat_threads(limit: int | None = Query(default=None, ge=1)) -> dict[str, Any]:
        return {"ok": True, "threads": ops_engine.list_chat_threads(limit=limit)}

    @app.put("/api/chat/threads/{thread_id}", dependencies=[Depends(require_auth)])
    async def put_chat_thread(thread_id: str, body: ChatThreadUpsertRequest) -> dict[str, Any]:
        try:
            saved = ops_engine.upsert_chat_thread(
                {
                    "id": thread_id,
                    "title": body.title,
                    "updatedAt": body.updatedAt,
                    "messages": body.messages,
                }
            )
            return {"ok": True, "thread": saved}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/chat/threads/sync", dependencies=[Depends(require_auth)])
    async def post_chat_threads_sync(body: ChatThreadsSyncRequest) -> dict[str, Any]:
        merged = ops_engine.sync_chat_threads([t.model_dump() for t in body.threads])
        return {"ok": True, "threads": merged}

    @app.delete("/api/chat/threads/{thread_id}", dependencies=[Depends(require_auth)])
    async def delete_chat_thread_route(thread_id: str) -> dict[str, Any]:
        removed = ops_engine.delete_chat_thread(thread_id)
        return {"ok": True, "removed": removed}

    # ── Cross-Device Quick Drop & Clipboard ───────────────────────────────────

    @app.get("/api/ops/drops")
    async def get_ops_drops(limit: int | None = Query(default=None, ge=1)) -> dict[str, Any]:
        return {"ok": True, "drops": ops_engine.list_drops(limit=limit)}

    @app.post("/api/ops/drops", dependencies=[Depends(require_auth)])
    async def post_ops_drop(body: QuickDropCreateRequest) -> dict[str, Any]:
        try:
            drop = ops_engine.create_drop(
                content=body.content,
                title=body.title,
                kind=body.kind,
                source_device=body.source_device,
                file_name=body.file_name,
                mime_type=body.mime_type,
                data_base64=body.data_base64,
                second_brain=second_brain,
                pin_to_brain=body.pin_to_brain,
            )
            return {"ok": True, "drop": drop}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/ops/drops/{drop_id}/to-brain", dependencies=[Depends(require_auth)])
    async def post_ops_drop_to_brain(drop_id: str) -> dict[str, Any]:
        try:
            return ops_engine.pin_drop_to_brain(drop_id, second_brain)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/ops/drops/{drop_id}", dependencies=[Depends(require_auth)])
    async def delete_ops_drop(drop_id: str) -> dict[str, Any]:
        removed = ops_engine.delete_drop(drop_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Drop not found")
        return {"ok": True, "removed": True}

    # ── Kulon Drafts & UNDIRA Assignment Studio ───────────────────────────────

    @app.get("/api/ops/kulon")
    async def get_ops_kulon() -> dict[str, Any]:
        return ops_engine.get_kulon_studio(campus_cache=store.get_campus())

    @app.get("/api/ops/campus/briefing")
    async def get_ops_campus_briefing(
        q: str = Query(default="", max_length=160),
    ) -> dict[str, Any]:
        from campus_engine import build_campus_briefing

        return build_campus_briefing(store.get_campus(), query=q)

    @app.post("/api/ops/kulon/drafts", dependencies=[Depends(require_auth)])
    async def post_ops_kulon_draft(body: KulonDraftSaveRequest) -> dict[str, Any]:
        try:
            return ops_engine.save_kulon_draft(
                filename=body.filename,
                course=body.course,
                title=body.title,
                message=body.message,
                lecturer=body.lecturer,
                prompt=body.prompt,
                subject=body.subject,
                url=body.url,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/api/ops/kulon/drafts/{filename}", dependencies=[Depends(require_auth)])
    async def delete_ops_kulon_draft(filename: str) -> dict[str, Any]:
        removed = ops_engine.delete_kulon_draft(filename)
        if not removed:
            raise HTTPException(status_code=404, detail="Draft not found")
        return {"ok": True, "removed": True}

    # ── Live Commute Radar (Pekayon ↔ Cikarang ↔ UNDIRA) ──────────────────────

    @app.get("/api/ops/commute")
    async def get_ops_commute(force: bool = Query(default=False)) -> dict[str, Any]:
        return await ops_engine.get_commute_radar(force=force)

    # ── Telegram Two-Way Sync (Conflict-Free with OpenClaw) ───────────────────

    @app.get("/api/ops/telegram/status")
    async def get_ops_telegram_status() -> dict[str, Any]:
        return ops_engine.get_telegram_status()

    @app.post("/api/ops/telegram/send", dependencies=[Depends(require_auth)])
    async def post_ops_telegram_send(body: TelegramSendRequest) -> dict[str, Any]:
        kind = (body.kind or "custom").strip().lower()
        text = (body.text or "").strip()
        if not text:
            if kind == "morning_brief":
                campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
                brief = intel_engine.generate_morning_brief(campus_data=campus, force=False)
                commute = await ops_engine.get_commute_radar(force=False)
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                text = ops_engine.format_telegram_brief(
                    morning_brief=brief,
                    commute=commute,
                    kulon=kulon,
                )
            elif kind == "bom":
                targets = intel_engine.refresh_hardware_targets()
                total_best = sum(
                    int(t.get("last_price_idr") or t.get("lowest_price_idr") or 0)
                    for t in targets
                )
                total_target = sum(int(t.get("target_price_idr") or 0) for t in targets)
                text = ops_engine.format_telegram_brief(
                    bom_summary={
                        "total_best_idr": total_best,
                        "target_budget_idr": total_target,
                        "items": targets,
                    }
                )
            elif kind == "kulon":
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                text = ops_engine.format_telegram_brief(kulon=kulon)
            else:
                raise HTTPException(status_code=422, detail="Message text is required for custom Telegram send")
        return await ops_engine.send_telegram_message(text, kind=kind, intel_engine=intel_engine)

    @app.post("/api/ops/telegram/send-document", dependencies=[Depends(require_private_artifact_auth)])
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

    @app.post("/api/ops/telegram/sync-inbound", dependencies=[Depends(require_auth)])
    async def post_ops_telegram_sync_inbound() -> dict[str, Any]:
        return await ops_engine.sync_telegram_inbound(
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    # ── Automations Studio, Live Service Logs & Online SQLite Backup ──────────

    @app.get("/api/ops/automations")
    async def get_ops_automations() -> dict[str, Any]:
        snap = intel_engine.get_status_snapshot()
        prog = snap.get("progress") if isinstance(snap.get("progress"), dict) else {}
        intel_auto = bool(
            prog.get("auto_scheduler")
            or snap.get("auto_scheduler")
            or snap.get("auto_scheduler_enabled")
        )
        return ops_engine.get_automations_overview(intel_auto_enabled=intel_auto)

    @app.post("/api/ops/automations/{job_id}/run", dependencies=[Depends(require_auth)])
    async def post_ops_automation_run(job_id: str) -> dict[str, Any]:
        import time as _time

        t0 = _time.monotonic()
        try:
            if job_id == "intel_crawl":
                res = await intel_engine.run_autonomous_cycle(force=True)
                summary = f"Crawled {res.get('fetched_items', 0)} items"
            elif job_id == "morning_brief":
                campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
                brief = intel_engine.generate_morning_brief(campus_data=campus, force=True, notify=False)
                commute = await ops_engine.get_commute_radar(force=False)
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                tg = await ops_engine.send_telegram_message(
                    ops_engine.format_telegram_brief(morning_brief=brief, commute=commute, kulon=kulon),
                    kind="morning_brief",
                    intel_engine=intel_engine,
                )
                res = {"brief": brief, "telegram": tg}
                summary = f"Brief generated · Telegram {'sent' if tg.get('delivered') else 'fallback'}"
            elif job_id == "commute_refresh":
                res = await ops_engine.get_commute_radar(force=True)
                summary = f"Risk: {res.get('overall_risk', 'unknown')} ({res.get('source', 'fallback')})"
            elif job_id == "telegram_inbound":
                res = await ops_engine.sync_telegram_inbound(second_brain=second_brain, intel_engine=intel_engine)
                summary = f"Ingested {res.get('ingested_count', 0)} Telegram item(s)"
            elif job_id == "sqlite_backup":
                res = ops_engine.run_sqlite_backup(keep=7)
                summary = f"Backed up {len(res.get('databases', []))} SQLite DB(s)"
            elif job_id == "dream_consolidation":
                res = learning_engine.run_dream_consolidation(
                    ops_engine=ops_engine,
                    second_brain=second_brain,
                    intel_engine=intel_engine,
                )
                summary = str(res.get("summary") or "Dream consolidation completed")
            else:
                raise HTTPException(status_code=404, detail=f"Unknown automation job: {job_id}")

            dur = int((_time.monotonic() - t0) * 1000)
            ops_engine.record_automation_run(job_id, "ok", summary, dur)
            return {"ok": True, "job_id": job_id, "summary": summary, "duration_ms": dur, "result": res}
        except HTTPException:
            raise
        except Exception as exc:
            dur = int((_time.monotonic() - t0) * 1000)
            ops_engine.record_automation_run(job_id, "error", str(exc), dur)
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/api/ops/logs")
    async def get_ops_logs(
        service: str = Query(default="aoi"),
        lines: int = Query(default=80, ge=10, le=250),
    ) -> dict[str, Any]:
        try:
            return ops_engine.read_service_logs(service=service, lines=lines)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/ops/backup", dependencies=[Depends(require_auth)])
    async def post_ops_backup() -> dict[str, Any]:
        res = ops_engine.run_sqlite_backup(keep=7)
        ops_engine.record_automation_run(
            "sqlite_backup",
            "ok",
            f"Backed up {len(res.get('databases', []))} SQLite DB(s)",
            0,
        )
        return res

    # ── Closed-Loop Self-Learning Lab (5 Metacognitive Loops) ─────────────────

    @app.get("/api/learning/status")
    async def get_learning_status() -> dict[str, Any]:
        return learning_engine.get_status()

    @app.post("/api/learning/dream", dependencies=[Depends(require_auth)])
    async def post_learning_dream() -> dict[str, Any]:
        res = learning_engine.run_dream_consolidation(
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
        )
        ops_engine.record_automation_run("dream_consolidation", "ok", res["summary"], 0)
        return res

    @app.post("/api/learning/candidates/{candidate_id}/decide", dependencies=[Depends(require_auth)])
    async def post_learning_candidate_decide(
        candidate_id: int, body: LearningCandidateDecisionRequest
    ) -> dict[str, Any]:
        try:
            return learning_engine.decide_candidate(candidate_id, body.decision)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/learning/reflexions", dependencies=[Depends(require_auth)])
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

    @app.delete("/api/learning/reflexions/{lesson_id}", dependencies=[Depends(require_auth)])
    async def delete_learning_reflexion(lesson_id: int) -> dict[str, Any]:
        removed = learning_engine.delete_reflexion(lesson_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Reflexion not found")
        return {"ok": True, "removed": True}

    @app.post("/api/learning/predictions", dependencies=[Depends(require_auth)])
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

    @app.post("/api/learning/predictions/{prediction_id}/resolve", dependencies=[Depends(require_auth)])
    async def post_learning_prediction_resolve(
        prediction_id: int, body: PredictionResolveRequest
    ) -> dict[str, Any]:
        try:
            return learning_engine.resolve_prediction(prediction_id, body.outcome, body.note)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/learning/gaps/scan", dependencies=[Depends(require_auth)])
    async def post_learning_gaps_scan() -> dict[str, Any]:
        return learning_engine.scan_knowledge_gaps(
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    @app.post("/api/learning/gaps/{gap_id}/research", dependencies=[Depends(require_auth)])
    async def post_learning_gap_research(gap_id: int) -> dict[str, Any]:
        try:
            return await learning_engine.research_gap(
                gap_id,
                intel_engine=intel_engine,
                second_brain=second_brain,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/learning/gaps/{gap_id}/dismiss", dependencies=[Depends(require_auth)])
    async def post_learning_gap_dismiss(gap_id: int) -> dict[str, Any]:
        if not learning_engine.dismiss_gap(gap_id):
            raise HTTPException(status_code=404, detail="Gap not found")
        return {"ok": True, "dismissed": True}

    @app.post("/api/learning/skills/crystallize", dependencies=[Depends(require_auth)])
    async def post_learning_skill_crystallize(
        body: SkillCrystallizeRequest | None = None,
    ) -> dict[str, Any]:
        return learning_engine.crystallize_skill_draft(
            topic=body.topic if body else None,
            ops_engine=ops_engine,
        )

    @app.post("/api/learning/skills/{draft_id}/install", dependencies=[Depends(require_auth)])
    async def post_learning_skill_install(draft_id: int) -> dict[str, Any]:
        try:
            return learning_engine.install_skill_draft(draft_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/learning/skills/{draft_id}/reject", dependencies=[Depends(require_auth)])
    async def post_learning_skill_reject(draft_id: int) -> dict[str, Any]:
        if not learning_engine.reject_skill_draft(draft_id):
            raise HTTPException(status_code=404, detail="Skill draft not found")
        return {"ok": True, "rejected": True}

    @app.post("/api/learning/facts", dependencies=[Depends(require_auth)])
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
                    meta={"id": fact["id"], "category": fact.get("category", "context")},
                )
            return {"ok": True, "fact": fact}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.put("/api/learning/facts/{fact_id}", dependencies=[Depends(require_auth)])
    async def put_learning_fact(fact_id: int, body: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = learning_engine.correct_personal_fact(
                fact_id,
                str(body.get("fact") or ""),
                category=body.get("category"),
                reason=str(body.get("reason") or "user_correction"),
            )
            if resolved_live:
                await asyncio.to_thread(vector_engine.delete_document, f"personal_fact:{fact_id}")
                await asyncio.to_thread(
                    vector_engine.upsert_document,
                    doc_key=f"personal_fact:{updated['id']}",
                    kind="personal_fact",
                    title=f"Personal ({updated.get('category', 'context')})",
                    text=str(updated.get("fact") or ""),
                    meta={"id": updated["id"], "category": updated.get("category", "context")},
                )
            return {"ok": True, "fact": updated}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/api/learning/facts/{fact_id}", dependencies=[Depends(require_auth)])
    async def delete_learning_fact(fact_id: int) -> dict[str, Any]:
        if not learning_engine.archive_personal_fact(fact_id):
            raise HTTPException(status_code=404, detail="Personal fact not found")
        if resolved_live:
            await asyncio.to_thread(vector_engine.delete_document, f"personal_fact:{fact_id}")
        return {"ok": True, "archived": True}

    # ── Persistent Identity Core, Personality Evolution & Cognitive Audit ─────

    @app.get("/api/cognitive/identity")
    async def get_cognitive_identity() -> dict[str, Any]:
        return {"ok": True, "identity": learning_engine.get_identity_core()}

    @app.put("/api/cognitive/identity", dependencies=[Depends(require_auth)])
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

    @app.post("/api/cognitive/identity/restore/{version}", dependencies=[Depends(require_auth)])
    async def post_restore_identity(version: int) -> dict[str, Any]:
        try:
            return {"ok": True, "identity": learning_engine.restore_identity_revision(version)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/cognitive/personality")
    async def get_cognitive_personality() -> dict[str, Any]:
        return {"ok": True, **learning_engine.get_personality_state()}

    @app.post("/api/cognitive/personality/freeze", dependencies=[Depends(require_auth)])
    async def post_freeze_personality(body: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, **learning_engine.set_personality_frozen(bool(body.get("frozen", True)))}

    @app.post("/api/cognitive/personality/adjust", dependencies=[Depends(require_auth)])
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

    @app.post("/api/cognitive/personality/revert/{history_id}", dependencies=[Depends(require_auth)])
    async def post_revert_personality(history_id: int) -> dict[str, Any]:
        try:
            return {"ok": True, **learning_engine.revert_personality_change(history_id)}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/cognitive/audit")
    async def get_cognitive_audit() -> dict[str, Any]:
        return learning_engine.audit_knowledge_coverage(
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    @app.post("/api/cognitive/cycle", dependencies=[Depends(require_auth)])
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

    @app.post("/api/cognitive/pause", dependencies=[Depends(require_auth)])
    async def post_cognitive_pause(body: dict[str, Any]) -> dict[str, Any]:
        paused = learning_engine.set_learning_paused(bool(body.get("paused", True)))
        return {"ok": True, "paused": paused}

    @app.get("/api/cognitive/journal")
    async def get_cognitive_journal(limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
        return {
            "ok": True,
            "paused": learning_engine.is_learning_paused(),
            "entries": learning_engine.list_cognitive_journal(limit=limit),
        }

    @app.get("/api/cognitive/soak")
    async def get_cognitive_soak() -> dict[str, Any]:
        return learning_engine.get_soak_metrics()

    # ── Hybrid Semantic Vector Memory (Qdrant + ONNX Embeddings + Reranker) ──

    @app.get("/api/vector/status")
    async def get_vector_status() -> dict[str, Any]:
        return await asyncio.to_thread(vector_engine.get_status)

    # ── Local ONNX OCR Engine (RapidOCR PP-OCRv4 + PyMuPDF) ──────────────────

    @app.get("/api/ocr/status")
    async def get_ocr_engine_status() -> dict[str, Any]:
        from ocr_engine import get_ocr_status

        return get_ocr_status()

    @app.post("/api/ocr/extract", dependencies=[Depends(require_auth)])
    async def post_ocr_extract(body: OcrExtractRequest) -> dict[str, Any]:
        import base64 as _b64

        from ocr_engine import extract_pdf_with_ocr, ocr_image_bytes

        raw_b64 = body.data_base64.split(",", 1)[1] if "," in body.data_base64 else body.data_base64
        try:
            raw_bytes = _b64.b64decode(raw_b64, validate=False)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid base64 payload: {exc}") from exc
        is_pdf = body.mime_type.lower() == "application/pdf" or body.filename.lower().endswith(".pdf")
        if is_pdf:
            return await asyncio.to_thread(extract_pdf_with_ocr, raw_bytes)
        return await asyncio.to_thread(ocr_image_bytes, raw_bytes)

    @app.post("/api/vector/sync", dependencies=[Depends(require_auth)])
    async def post_vector_sync(force: bool = Query(default=False)) -> dict[str, Any]:
        return await asyncio.to_thread(
            vector_engine.sync_all,
            learning_engine=learning_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            store=store,
            force=force,
        )

    @app.get("/api/vector/search")
    async def get_vector_search(
        q: str = Query(..., min_length=2, max_length=240),
        kind: str | None = Query(default=None),
        limit: int = Query(default=8, ge=1, le=20),
    ) -> dict[str, Any]:
        kinds = [k.strip() for k in kind.split(",") if k.strip()] if kind else None
        fts_hits: list[dict[str, Any]] = []
        if not kinds or "brain_note" in kinds:
            try:
                if second_brain.db_path.is_file():
                    for n in second_brain.list_notes(query=q, limit=6):
                        fts_hits.append(
                            {
                                "doc_key": f"brain_note:{n.get('note_key')}",
                                "kind": "brain_note",
                                "title": str(n.get("title") or ""),
                                "text": str(n.get("excerpt") or ""),
                                "meta": {"folder_label": n.get("folder_label")},
                            }
                        )
            except Exception:
                pass
        if not kinds or "personal_fact" in kinds:
            try:
                if learning_engine.db_path.is_file():
                    for f in learning_engine.recall_personal_facts(q, limit=6):
                        fts_hits.append(
                            {
                                "doc_key": f"personal_fact:{f['id']}",
                                "kind": "personal_fact",
                                "title": f"Personal ({f.get('category', 'context')})",
                                "text": str(f.get("fact") or ""),
                                "meta": {"category": f.get("category")},
                            }
                        )
            except Exception:
                pass
        results, mode = await asyncio.to_thread(
            vector_engine.hybrid_search,
            q,
            kinds=kinds,
            fts_candidates=fts_hits,
            top_k=limit,
            use_reranker=True,
        )
        return {"ok": True, "query": q, "mode": mode, "count": len(results), "results": results}

    @app.get("/api/mesh/status")
    async def get_mesh_status() -> dict[str, Any]:
        return compute_mesh.get_status()

    @app.post("/api/mesh/register", dependencies=[Depends(require_auth)])
    async def post_mesh_register(body: dict[str, Any]) -> dict[str, Any]:
        try:
            worker = compute_mesh.register_worker(body)
            return {"ok": True, "worker": worker}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/mesh/heartbeat", dependencies=[Depends(require_auth)])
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

    @app.post("/api/mesh/authorize", dependencies=[Depends(require_auth)])
    async def post_mesh_authorize(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return compute_mesh.authorize_worker(
                str(body.get("worker_id") or ""),
                scope=str(body.get("scope") or "session"),
                profile=str(body.get("profile") or "eco"),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/mesh/renew", dependencies=[Depends(require_auth)])
    async def post_mesh_renew(body: dict[str, Any]) -> dict[str, Any]:
        return compute_mesh.renew_session_lease(str(body.get("worker_id") or ""))

    @app.post("/api/mesh/revoke", dependencies=[Depends(require_auth)])
    async def post_mesh_revoke(body: dict[str, Any]) -> dict[str, Any]:
        return compute_mesh.revoke_worker(
            str(body.get("worker_id") or ""),
            reason=str(body.get("reason") or "manual_revoke"),
        )

    @app.post("/api/mesh/emergency-stop", dependencies=[Depends(require_auth)])
    async def post_mesh_emergency_stop() -> dict[str, Any]:
        return compute_mesh.emergency_stop(reason="user_emergency_stop")

    @app.post("/api/mesh/jobs", dependencies=[Depends(require_auth)])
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

    @app.post("/api/mesh/jobs/claim", dependencies=[Depends(require_auth)])
    async def post_mesh_claim(body: dict[str, Any]) -> dict[str, Any]:
        job = compute_mesh.claim_next_job(str(body.get("worker_id") or ""))
        return {"ok": True, "job": job}

    @app.post("/api/mesh/jobs/{job_id}/complete", dependencies=[Depends(require_auth)])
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

    @app.post("/api/mesh/diagnostic", dependencies=[Depends(require_auth)])
    async def post_mesh_diagnostic() -> dict[str, Any]:
        try:
            return compute_mesh.enqueue_diagnostic_job()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/ops/alerts")
    async def get_ops_alerts() -> dict[str, Any]:
        return {
            "ok": True,
            "rules": proactive_engine.list_alert_rules(),
            "events": proactive_engine.list_alert_events(limit=30),
        }

    @app.post("/api/ops/alerts/rules", dependencies=[Depends(require_auth)])
    async def post_ops_alert_rule(body: AlertRuleCreateRequest) -> dict[str, Any]:
        try:
            rule = proactive_engine.add_alert_rule(
                label=body.label,
                kind=body.kind,
                target=body.target,
                operator=body.operator,
                threshold=body.threshold,
                cooldown_minutes=body.cooldown_minutes,
            )
            return {"ok": True, "rule": rule}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.delete("/api/ops/alerts/rules/{rule_id}", dependencies=[Depends(require_auth)])
    async def delete_ops_alert_rule(rule_id: int) -> dict[str, Any]:
        deleted = proactive_engine.delete_alert_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Alert rule not found")
        return {"ok": True, "deleted": rule_id}

    @app.post("/api/ops/alerts/evaluate", dependencies=[Depends(require_auth)])
    async def post_ops_alerts_evaluate(body: AlertEvaluateRequest | None = None) -> dict[str, Any]:
        notify = body.notify_telegram if body is not None else True
        return await proactive_engine.evaluate_alerts(
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            campus_data=store.get_campus(),
            notify_telegram=notify,
        )

    @app.post("/api/ops/kulon/auto-draft", dependencies=[Depends(require_auth)])
    async def post_ops_kulon_auto_draft(body: KulonAutoDraftRequest) -> dict[str, Any]:
        return await proactive_engine.auto_draft_kulon_response(
            course=body.course,
            title=body.title,
            prompt=body.prompt,
            lecturer=body.lecturer,
            filename=body.filename,
            ops_engine=ops_engine,
            second_brain=second_brain,
            vector_engine=vector_engine if resolved_live else None,
        )

    @app.get("/api/ops/calendar/feed.ics")
    async def get_ops_calendar_ics() -> Response:
        tasks = store.list_ephemeral_tasks()
        ics_body = proactive_engine.build_combined_ics_feed(tasks=tasks)
        return Response(
            content=ics_body,
            media_type="text/calendar; charset=utf-8",
            headers={
                "Content-Disposition": 'inline; filename="aoi-calendar.ics"',
                "Cache-Control": "no-cache",
            },
        )

    @app.get("/api/ops/calendar/events")
    async def get_ops_calendar_events() -> dict[str, Any]:
        return {"ok": True, "events": proactive_engine.list_calendar_events()}

    @app.post("/api/ops/calendar/events", dependencies=[Depends(require_auth)])
    async def post_ops_calendar_event(body: CalendarEventCreateRequest) -> dict[str, Any]:
        try:
            evt = proactive_engine.add_calendar_event(
                title=body.title,
                start_iso=body.start_iso,
                end_iso=body.end_iso,
                notes=body.notes,
            )
            return {"ok": True, "event": evt}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/ops/gmail/digest")
    async def get_ops_gmail_digest(limit: int = Query(default=8, ge=1, le=20)) -> dict[str, Any]:
        return await asyncio.to_thread(proactive_engine.fetch_gmail_digest, limit)

    @app.get("/api/ops/github/activity")
    async def get_ops_github_activity(
        username: str = Query(default="halfthew0rldaway", min_length=1, max_length=60),
        force: bool = Query(default=False),
    ) -> dict[str, Any]:
        return await proactive_engine.get_github_activity(username=username, force=force)

    @app.post("/api/ops/briefing/podcast", dependencies=[Depends(require_auth)])
    async def post_ops_briefing_podcast(body: PodcastGenerateRequest | None = None) -> dict[str, Any]:
        send_tg = body.send_to_telegram if body is not None else True
        return await proactive_engine.generate_morning_podcast(
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            campus_data=store.get_campus(),
            send_to_telegram=send_tg,
        )

    @app.get("/api/ops/briefing/podcast/latest")
    async def get_ops_briefing_podcast_latest() -> FileResponse:
        if not proactive_engine.podcast_dir.is_dir():
            raise HTTPException(status_code=404, detail="No morning podcast generated yet")
        mp3s = sorted(proactive_engine.podcast_dir.glob("morning-brief-*.mp3"), reverse=True)
        if not mp3s:
            raise HTTPException(status_code=404, detail="No morning podcast generated yet")
        return FileResponse(
            mp3s[0],
            media_type="audio/mpeg",
            filename=mp3s[0].name,
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/ops/digest/url", dependencies=[Depends(require_auth)])
    async def post_ops_digest_url(body: UrlDigestRequest) -> dict[str, Any]:
        try:
            return await proactive_engine.digest_url(
                url=body.url,
                second_brain=second_brain,
                vector_engine=vector_engine if resolved_live else None,
                ops_engine=ops_engine,
                send_to_telegram=body.send_to_telegram,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/ops/clipboard")
    async def get_ops_clipboard() -> dict[str, Any]:
        return proactive_engine.get_clipboard()

    @app.post("/api/ops/clipboard", dependencies=[Depends(require_auth)])
    async def post_ops_clipboard(body: ClipboardSetRequest) -> dict[str, Any]:
        return proactive_engine.set_clipboard(text=body.text, device=body.device)

    @app.post("/api/ops/macros/{macro_id}", dependencies=[Depends(require_auth)])
    async def post_ops_macro(macro_id: str) -> dict[str, Any]:
        clean = macro_id.strip().lower()
        steps: list[dict[str, Any]] = []
        if clean == "coding_mode":
            proto_res = await run_protocol("workshop", hours=3.0)
            steps.append({"step": "protocol_workshop", "ok": bool(proto_res.get("ok"))})
            return {"ok": True, "macro": clean, "summary": "Coding Mode activated (Workshop protocol 3h).", "steps": steps}
        if clean == "health_sweep":
            alerts_res = await proactive_engine.evaluate_alerts(
                ops_engine=ops_engine,
                intel_engine=intel_engine,
                campus_data=store.get_campus(),
                notify_telegram=False,
            )
            steps.append({"step": "alerts_sweep", "triggered": alerts_res.get("triggered_count", 0)})
            if resolved_live:
                vec_res = await asyncio.to_thread(
                    vector_engine.sync_all,
                    learning_engine=learning_engine,
                    second_brain=second_brain,
                    intel_engine=intel_engine,
                    store=store,
                    force=False,
                )
                steps.append({"step": "vector_sync", "ok": bool(vec_res.get("ok"))})
            return {"ok": True, "macro": clean, "summary": f"Health Sweep complete ({alerts_res.get('triggered_count', 0)} alerts).", "steps": steps}
        if clean == "kulon_fresh":
            sync_res = await ops_engine.sync_kulon_now()
            steps.append({"step": "kulon_sync", "ok": bool(sync_res.get("ok"))})
            return {"ok": bool(sync_res.get("ok")), "macro": clean, "summary": sync_res.get("summary") or "Kulon sync triggered.", "steps": steps}
        if clean in {"lock_pc", "sleep_pc"}:
            action = "pc_lock" if clean == "lock_pc" else "pc_sleep"
            res = await run_node_action(action)
            steps.append({"step": action, "ok": bool(res.get("ok")), "detail": res.get("stderr") or res.get("stdout") or ""})
            return {"ok": bool(res.get("ok")), "macro": clean, "summary": f"Dispatched {action} to Windows PC.", "steps": steps}
        raise HTTPException(
            status_code=422,
            detail="Unsupported macro. Allowed: coding_mode, health_sweep, kulon_fresh, lock_pc, sleep_pc",
        )

    @app.post("/api/ops/research/deep", dependencies=[Depends(require_auth)])
    async def post_ops_deep_research(body: DeepResearchRequest) -> dict[str, Any]:
        try:
            return await proactive_engine.run_deep_research(
                topic=body.topic,
                second_brain=second_brain,
                vector_engine=vector_engine if resolved_live else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/ops/wrapped/weekly", dependencies=[Depends(require_auth)])
    async def post_ops_weekly_wrapped(body: WeeklyWrappedRequest | None = None) -> dict[str, Any]:
        send_tg = body.send_to_telegram if body is not None else True
        return await proactive_engine.generate_weekly_wrapped(
            learning_engine=learning_engine,
            ops_engine=ops_engine,
            second_brain=second_brain,
            vector_engine=vector_engine if resolved_live else None,
            campus_data=store.get_campus(),
            send_to_telegram=send_tg,
        )

    @app.get("/api/web/capabilities")
    async def get_web_capabilities() -> dict[str, Any]:
        return web_intel.get_capabilities()

    @app.get("/api/web/cache/stats")
    async def get_web_cache_stats() -> dict[str, Any]:
        return web_intel.get_cache_stats()

    @app.get("/api/web/route")
    async def get_web_route(q: str = Query(..., min_length=1, max_length=400)) -> dict[str, Any]:
        internal_hits = 0
        if second_brain.db_path.is_file():
            try:
                internal_hits = len(second_brain.list_notes(query=q, limit=3))
            except Exception:
                pass
        return {"ok": True, "query": q, "internal_hits": internal_hits, **route_research_mode(q, internal_hits=internal_hits)}

    @app.post("/api/web/search", dependencies=[Depends(require_auth)])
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

    @app.post("/api/web/fetch", dependencies=[Depends(require_auth)])
    async def post_web_fetch(body: WebFetchRequest) -> dict[str, Any]:
        return await web_intel.fetch_url(
            body.url,
            force_refresh=body.force_refresh,
            allow_browser_escalation=body.allow_browser_escalation,
        )

    @app.post("/api/web/browse", dependencies=[Depends(require_auth)])
    async def post_web_browse(body: WebFetchRequest) -> dict[str, Any]:
        return await web_intel.browse_page(body.url)

    @app.post("/api/web/research", dependencies=[Depends(require_auth)])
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

    @app.get("/api/web/research/sessions")
    async def get_web_research_sessions(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "sessions": web_intel.list_research_sessions(limit=limit)}

    @app.get("/api/web/research/sessions/{session_id}")
    async def get_web_research_session(session_id: str) -> dict[str, Any]:
        sess = web_intel.get_research_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Research session not found")
        return {"ok": True, "session": sess}

    @app.post("/api/web/research/sessions/{session_id}/cancel", dependencies=[Depends(require_auth)])
    async def post_web_research_cancel(session_id: str) -> dict[str, Any]:
        return web_intel.cancel_research(session_id)

    @app.post("/api/voice/tts")
    async def post_voice_tts(body: VoiceTtsRequest) -> Response:
        audio_bytes, media_type, meta = await synthesize_speech_with_meta(
            body.text,
            lang=body.lang,
            voice_id=body.voice_id,
            rate=body.rate,
        )
        if not audio_bytes:
            raise HTTPException(status_code=503, detail="Speech synthesis engine unavailable")
        resp_headers = {
            "Cache-Control": "no-store",
            "X-Friday-Voice-Engine": meta.get("engine", "unknown"),
            "X-Friday-Voice-Id": meta.get("voice_id", "unknown"),
        }
        if meta.get("fallback_from"):
            resp_headers["X-Friday-Voice-Fallback"] = meta["fallback_from"]
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers=resp_headers,
        )

    @app.post("/api/voice/stt")
    async def post_voice_stt(request: Request, lang: str = Query(default="id-ID")) -> dict[str, Any]:
        raw_audio = await request.body()
        if len(raw_audio) > 12 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio clip too large (max 12MB)")
        result = await transcribe_audio(raw_audio, lang=lang)
        if not result.get("ok"):
            return JSONResponse(status_code=422, content=result)
        return result

    # ── Personal OS: World State, Projects, Goals, Proactive, Automations, Inbox, Dossiers ──

    @app.get("/api/os/world-state")
    async def get_os_world_state(
        refresh: bool = Query(default=False),
        domain: str | None = Query(default=None),
    ) -> dict[str, Any]:
        if refresh:
            await asyncio.to_thread(
                personal_os.refresh_world_state_from_sources,
                store=store,
                ops_engine=ops_engine,
                compute_mesh=compute_mesh,
                intel_engine=intel_engine,
            )
        return personal_os.get_world_state(domain=domain)

    @app.post("/api/os/world-state", dependencies=[Depends(require_auth)])
    async def post_os_world_state(body: dict[str, Any]) -> dict[str, Any]:
        try:
            entry = personal_os.update_world_state(
                domain=str(body.get("domain", "personal")),
                key=str(body.get("key", "note")),
                value=body.get("value"),
                source=str(body.get("source", "api")),
                ttl_minutes=int(body.get("ttl_minutes", 120)),
                confidence=float(body.get("confidence", 1.0)),
                state_kind=str(body.get("state_kind", "confirmed")),
            )
            return {"ok": True, "entry": entry}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/os/projects")
    async def get_os_projects() -> dict[str, Any]:
        return {"ok": True, "projects": personal_os.list_projects()}

    @app.post("/api/os/projects", dependencies=[Depends(require_auth)])
    async def post_os_project(body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(status_code=422, detail="Project name is required")
        proj = personal_os.upsert_project(
            project_id=body.get("project_id"),
            name=name,
            repo_path=str(body.get("repo_path", "")),
            branch=str(body.get("branch", "")),
            summary=str(body.get("summary", "")),
            status=str(body.get("status", "active")),
            next_actions=body.get("next_actions"),
        )
        return {"ok": True, "project": proj}

    @app.post("/api/os/projects/{project_id}/decisions", dependencies=[Depends(require_auth)])
    async def post_os_project_decision(project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            proj = personal_os.record_project_decision(
                project_id,
                decision=str(body.get("decision", "")),
                rationale=str(body.get("rationale", "")),
            )
            return {"ok": True, "project": proj}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/os/projects/{project_id}/handoff", dependencies=[Depends(require_auth)])
    async def post_os_project_handoff(project_id: str) -> dict[str, Any]:
        try:
            handoff = personal_os.generate_project_handoff(project_id, active_tasks=ops_engine.list_pocketdock_tasks())
            return {"ok": True, "handoff": handoff}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/os/goals")
    async def get_os_goals(status: str | None = Query(default=None)) -> dict[str, Any]:
        return {"ok": True, "goals": personal_os.list_goals(status=status)}

    @app.post("/api/os/goals", dependencies=[Depends(require_auth)])
    async def post_os_goal(body: dict[str, Any]) -> dict[str, Any]:
        title = str(body.get("title", "")).strip()
        if not title:
            raise HTTPException(status_code=422, detail="Goal title is required")
        goal = personal_os.upsert_goal(
            goal_id=body.get("goal_id"),
            title=title,
            domain=str(body.get("domain", "personal")),
            priority=int(body.get("priority", 3)),
            status=str(body.get("status", "active")),
            progress_pct=int(body.get("progress_pct", 0)),
            linked_project_id=str(body.get("linked_project_id", "")),
            linked_task_ids=body.get("linked_task_ids"),
            research_topics=body.get("research_topics"),
            due_at=str(body.get("due_at", "")),
            source=str(body.get("source", "user")),
            notes=str(body.get("notes", "")),
        )
        return {"ok": True, "goal": goal}

    @app.get("/api/os/proactive")
    async def get_os_proactive(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "notifications": personal_os.list_proactive_notifications(limit=limit)}

    @app.post("/api/os/proactive/evaluate", dependencies=[Depends(require_auth)])
    async def post_os_proactive_evaluate() -> dict[str, Any]:
        return personal_os.evaluate_proactive_triggers(ops_engine=ops_engine, store=store)

    @app.post("/api/os/proactive/{notification_id}/feedback", dependencies=[Depends(require_auth)])
    async def post_os_proactive_feedback(notification_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.submit_proactive_feedback(notification_id, str(body.get("feedback", "")))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/os/automations")
    async def get_os_automations() -> dict[str, Any]:
        return {
            "ok": True,
            "rules": personal_os.list_automation_rules(),
            "audit": personal_os.get_automation_audit(limit=30),
        }

    @app.post("/api/os/automations/rules", dependencies=[Depends(require_auth)])
    async def post_os_automation_rule(body: dict[str, Any]) -> dict[str, Any]:
        try:
            rule = personal_os.upsert_automation_rule(
                rule_id=body.get("rule_id"),
                name=str(body.get("name", "Untitled Rule")),
                event_type=str(body.get("event_type", "manual")),
                conditions=body.get("conditions"),
                action_type=str(body.get("action_type", "")),
                action_payload=body.get("action_payload"),
                enabled=bool(body.get("enabled", True)),
                cooldown_seconds=int(body.get("cooldown_seconds", 300)),
                max_runs_per_hour=int(body.get("max_runs_per_hour", 6)),
            )
            return {"ok": True, "rule": rule}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/os/automations/events", dependencies=[Depends(require_auth)])
    async def post_os_automation_event(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.evaluate_automation_event(
            event_type=str(body.get("event_type", "")),
            payload=body.get("payload"),
            idempotency_key=str(body.get("idempotency_key", "")),
            dry_run=bool(body.get("dry_run", False)),
            ops_engine=ops_engine,
            store=store,
        )

    @app.get("/api/os/workflows")
    async def get_os_workflows() -> dict[str, Any]:
        return {"ok": True, "workflows": personal_os.list_workflow_candidates()}

    @app.post("/api/os/workflows/patterns", dependencies=[Depends(require_auth)])
    async def post_os_workflow_pattern(body: dict[str, Any]) -> dict[str, Any]:
        wf = personal_os.record_task_pattern(
            title=str(body.get("title", "")),
            steps=list(body.get("steps") or []),
            description=str(body.get("description", "")),
        )
        return {"ok": True, "workflow": wf}

    @app.post("/api/os/workflows/{workflow_id}/review", dependencies=[Depends(require_auth)])
    async def post_os_workflow_review(workflow_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            wf = personal_os.review_workflow_candidate(workflow_id, str(body.get("decision", "")))
            return {"ok": True, "workflow": wf}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/os/inbox")
    async def get_os_inbox(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "items": personal_os.list_inbox_items(limit=limit)}

    @app.post("/api/os/inbox", dependencies=[Depends(require_auth)])
    async def post_os_inbox(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.ingest_inbox_item(
                content=str(body.get("content", "")),
                kind=str(body.get("kind", "auto")),
                source_channel=str(body.get("source_channel", "web")),
                ops_engine=ops_engine,
                second_brain=second_brain,
                learning_engine=learning_engine,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/api/os/dossiers")
    async def get_os_dossiers(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "dossiers": personal_os.list_research_dossiers(limit=limit)}

    @app.post("/api/os/dossiers", dependencies=[Depends(require_auth)])
    async def post_os_dossier(body: dict[str, Any]) -> dict[str, Any]:
        topic = str(body.get("topic", "")).strip()
        if not topic:
            raise HTTPException(status_code=422, detail="Topic is required")
        dossier = personal_os.create_research_dossier(
            topic=topic,
            goal_id=str(body.get("goal_id", "")),
            summary=str(body.get("summary", "")),
            intel_engine=intel_engine,
            second_brain=second_brain,
        )
        return {"ok": True, "dossier": dossier}

    @app.post("/api/os/study-pack", dependencies=[Depends(require_auth)])
    async def post_os_study_pack(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.generate_study_pack(
            topic=str(body.get("topic", "")),
            mode=str(body.get("mode", "quiz")),
            second_brain=second_brain,
        )

    @app.post("/api/os/ambient", dependencies=[Depends(require_auth)])
    async def post_os_ambient(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.set_ambient_context(
            session_id=str(body.get("session_id", "web-session")),
            device_label=str(body.get("device_label", "web-client")),
            opted_in=bool(body.get("opted_in", False)),
            context=body.get("context"),
            ttl_minutes=int(body.get("ttl_minutes", 60)),
        )

    @app.get("/api/os/timeline")
    async def get_os_timeline(
        limit: int = Query(default=40, ge=1, le=150),
        domain: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {"ok": True, "events": personal_os.get_timeline(limit=limit, domain=domain)}

    @app.get("/api/os/capabilities")
    async def get_os_capabilities() -> dict[str, Any]:
        return personal_os.get_capability_registry(
            vector_engine=vector_engine,
            compute_mesh=compute_mesh,
            ops_engine=ops_engine,
        )

    @app.post("/api/os/preview-action", dependencies=[Depends(require_auth)])
    async def post_os_preview_action(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.preview_action(
            action_type=str(body.get("action_type", "")),
            target=str(body.get("target", "")),
            params=body.get("params"),
        )

    @app.post("/api/os/route", dependencies=[Depends(require_auth)])
    async def post_os_route(body: dict[str, Any]) -> dict[str, Any]:
        from friday_chat import route_intelligence_request

        return {
            "ok": True,
            "route": route_intelligence_request(
                str(body.get("message", "")),
                has_attachments=bool(body.get("has_attachments", False)),
                council_requested=bool(body.get("council_requested", False)),
            ),
        }

    @app.post("/api/os/backup/create", dependencies=[Depends(require_auth)])
    async def post_os_backup_create(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import create_cognitive_backup

        passphrase = str(body.get("passphrase", ""))
        try:
            return await asyncio.to_thread(create_cognitive_backup, resolved_workspace, passphrase)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/os/backup/verify", dependencies=[Depends(require_auth)])
    async def post_os_backup_verify(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import verify_cognitive_backup

        try:
            return await asyncio.to_thread(
                verify_cognitive_backup,
                Path(str(body.get("path", ""))),
                str(body.get("passphrase", "")),
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/os/backup/restore", dependencies=[Depends(require_auth)])
    async def post_os_backup_restore(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import restore_cognitive_backup

        target = Path(str(body.get("target_workspace") or resolved_workspace))
        try:
            return await asyncio.to_thread(
                restore_cognitive_backup,
                Path(str(body.get("path", ""))),
                str(body.get("passphrase", "")),
                target,
                dry_run=bool(body.get("dry_run", True)),
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/os/proactive/deliver-telegram", dependencies=[Depends(require_auth)])
    async def post_os_proactive_deliver_telegram(limit: int = Query(default=3, ge=1, le=10)) -> dict[str, Any]:
        return await personal_os.deliver_proactive_to_telegram(ops_engine, limit=limit)

    @app.post("/api/os/projects/{project_id}/sync-repo", dependencies=[Depends(require_auth)])
    async def post_os_project_sync_repo(project_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(personal_os.sync_repo_project_context, project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/os/goals/research", dependencies=[Depends(require_auth)])
    async def post_os_goals_research() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.run_autonomous_goal_research,
            intel_engine=intel_engine,
            second_brain=second_brain,
        )

    @app.get("/api/os/tasks/sessions")
    async def get_os_task_sessions(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "sessions": personal_os.list_task_sessions(limit=limit)}

    @app.post("/api/os/tasks/sessions", dependencies=[Depends(require_auth)])
    async def post_os_task_session(body: dict[str, Any]) -> dict[str, Any]:
        try:
            sess = personal_os.create_task_session(
                title=str(body.get("title", "Resumable Task")),
                steps=list(body.get("steps") or []),
                max_retries=int(body.get("max_retries", 2)),
                timeout_seconds=int(body.get("timeout_seconds", 30)),
            )
            return {"ok": True, "session": sess}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.post("/api/os/tasks/sessions/{session_id}/resume", dependencies=[Depends(require_auth)])
    async def post_os_task_session_resume(
        session_id: str,
        max_steps: int | None = Query(default=None, ge=1, le=20),
    ) -> dict[str, Any]:
        try:
            sess = personal_os.resume_task_session(
                session_id,
                ops_engine=ops_engine,
                store=store,
                max_steps=max_steps,
            )
            return {"ok": True, "session": sess}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/os/tasks/sessions/{session_id}/cancel", dependencies=[Depends(require_auth)])
    async def post_os_task_session_cancel(session_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "session": personal_os.cancel_task_session(session_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/os/search")
    async def get_os_unified_search(
        q: str = Query(..., min_length=1, max_length=240),
        limit: int = Query(default=12, ge=1, le=30),
    ) -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.unified_search,
            q,
            learning_engine=learning_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            vector_engine=vector_engine,
            limit=limit,
        )

    @app.get("/api/os/health")
    async def get_os_health() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.get_integration_health,
            vector_engine=vector_engine,
            ops_engine=ops_engine,
            compute_mesh=compute_mesh,
        )

    @app.get("/api/os/briefing")
    async def get_os_briefing() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.generate_daily_briefing,
            ops_engine=ops_engine,
            learning_engine=learning_engine,
            intel_engine=intel_engine,
            store=store,
        )

    if resolved_dist is not None and (resolved_dist / "index.html").is_file():
        assets_dir = resolved_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (resolved_dist / full_path).resolve()
                if candidate.is_relative_to(resolved_dist) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(
                resolved_dist / "index.html",
                headers={
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "strict-origin-when-cross-origin",
                },
            )

    @app.on_event("startup")
    async def _startup_autonomous_learning() -> None:
        if not os.getenv("PYTEST_CURRENT_TEST") and _env_bool("FRIDAY_INTEL_AUTO", True):
            intel_engine.toggle_auto_scheduler(True)
        if resolved_live and not os.getenv("PYTEST_CURRENT_TEST"):
            async def _warm_vectors() -> None:
                await asyncio.sleep(10)
                try:
                    await asyncio.to_thread(
                        vector_engine.sync_all,
                        learning_engine=learning_engine,
                        second_brain=second_brain,
                        intel_engine=intel_engine,
                        store=store,
                        force=False,
                    )
                    vector_engine.release_models()
                except Exception:
                    pass

            async def _autonomous_personal_os_loop() -> None:
                await asyncio.sleep(45)
                while True:
                    try:
                        await asyncio.to_thread(
                            personal_os.refresh_world_state_from_sources,
                            store=store,
                            ops_engine=ops_engine,
                            compute_mesh=compute_mesh,
                            intel_engine=intel_engine,
                        )
                        personal_os.evaluate_proactive_triggers(ops_engine=ops_engine, store=store)
                        await personal_os.deliver_proactive_to_telegram(ops_engine, limit=2)
                        await asyncio.to_thread(learning_engine.run_cognitive_cycle)
                    except Exception:
                        pass
                    await asyncio.sleep(900)

            asyncio.create_task(_warm_vectors())
            asyncio.create_task(_autonomous_personal_os_loop())

    @app.on_event("shutdown")
    async def _shutdown_autonomous_learning() -> None:
        intel_engine.toggle_auto_scheduler(False)
        vector_engine.close()

    return app


app = create_app()


if __name__ == "__main__":
    import uvicorn

    bind_host = os.getenv("FRIDAY_BIND_HOST", "127.0.0.1")
    port = int(os.getenv("FRIDAY_PORT", "18890"))
    uvicorn.run(app, host=bind_host, port=port)
