"""Domain APIRouter module: routes_conversation (Friday 3.0 Conversation Coordinator & Multi-Client Sync)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.context import AppContext, sse_event as _sse_event


class ConversationUtteranceRequest(BaseModel):
    conversation_id: str = Field(default="default", max_length=120)
    raw_transcript: str = Field(..., min_length=1, max_length=2000)
    client_id: str = Field(default="", max_length=120)
    surface: str = Field(default="desktop_notch", max_length=64)
    client_capabilities: list[str] = Field(default_factory=list)
    recent_options: list[str] = Field(default_factory=list)
    asr_confidence: float = Field(default=0.92, ge=0.0, le=1.0)
    asr_alternatives: list[str] = Field(default_factory=list)
    installed_apps: list[str] = Field(default_factory=list)
    foreground_app: str | None = Field(default=None, max_length=120)
    running_apps: list[str] = Field(default_factory=list)
    registered_protocols: list[str] = Field(default_factory=list)
    origin_device_id: str | None = Field(default=None, max_length=96)
    device_name: str = Field(default="", max_length=64)
    operating_system: str | None = Field(default=None, max_length=32)
    architecture: str = Field(default="", max_length=32)
    hostname: str = Field(default="", max_length=64)
    client_type: str = Field(default="", max_length=48)
    target_device_id: str | None = Field(default=None, max_length=96)


class AppContextSyncRequest(BaseModel):
    app_name: str = Field(..., min_length=1, max_length=120)
    action: Literal["requested", "launched", "activated"] = "launched"
    verified: bool = True
    foreground_app: str | None = Field(default=None, max_length=120)
    running_apps: list[str] = Field(default_factory=list)
    registered_protocols: list[str] = Field(default_factory=list)
    source: str = Field(default="desktop_notch", max_length=64)
    origin_device_id: str | None = Field(default=None, max_length=96)
    operating_system: str | None = Field(default=None, max_length=32)


class PronunciationAliasRequest(BaseModel):
    variant: str = Field(..., min_length=2, max_length=64)
    canonical: str = Field(..., min_length=1, max_length=64)
    category: Literal["application", "music", "entity"] = "application"
    accent_context: str = Field(default="", max_length=48)


class ConversationWakeRequest(BaseModel):
    client_id: str = Field(default="", max_length=120)
    surface: str = Field(default="desktop_notch", max_length=64)
    detect_ms: float | None = Field(default=None, ge=0.0, le=30000.0)


class ConversationPartialRequest(BaseModel):
    partial_text: str = Field(default="", max_length=600)
    client_id: str = Field(default="", max_length=120)
    surface: str = Field(default="desktop_notch", max_length=64)
    first_partial_ms: float | None = Field(default=None, ge=0.0, le=60000.0)


class ConversationObservationRequest(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=120)
    ok: bool = True
    summary: str = Field(default="", max_length=1000)
    error: str | None = Field(default=None, max_length=500)
    evidence: dict[str, Any] = Field(default_factory=dict)
    source: str = Field(default="desktop_notch", max_length=64)
    device_id: str | None = Field(default=None, max_length=96)


class ConversationApprovalRequest(BaseModel):
    step_id: str = Field(..., min_length=1, max_length=120)
    approved: bool


class ConversationCancelRequest(BaseModel):
    reason: str = Field(default="user_cancelled", max_length=120)
    cancel_modifications_only: bool = False


class ConversationInterruptRequest(BaseModel):
    client_id: str = Field(default="", max_length=120)
    surface: str = Field(default="desktop_notch", max_length=64)
    reason: str = Field(default="user_barge_in", max_length=120)
    barge_in_ms: float | None = Field(default=None, ge=0.0, le=30000.0)
    cancel_task: bool = False


class ConversationPlaybackLifecycleRequest(BaseModel):
    response_id: str = Field(..., min_length=1, max_length=120)
    client_id: str = Field(default="", max_length=120)
    surface: str = Field(default="desktop_notch", max_length=64)
    state: Literal["started", "completed", "interrupted"]
    reason: str = Field(default="", max_length=120)


class ConversationPlaybackOwnerRequest(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=120)
    surface: str = Field(default="aoi_web", max_length=64)


class DesktopObservationIngestRequest(BaseModel):
    frame_id: int = Field(..., ge=0)
    target_kind: Literal["monitor", "all", "window"] = "monitor"
    target_id: str = Field(default="primary", max_length=120)
    monitor_id: str = Field(default="", max_length=120)
    src_x: int = 0
    src_y: int = 0
    src_w: int = Field(default=0, ge=0)
    src_h: int = Field(default=0, ge=0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    scale_factor: float = Field(default=1.0, gt=0.0, le=5.0)
    rect_fingerprint: str = Field(default="", max_length=160)
    change_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    cursor_x: int = 0
    cursor_y: int = 0
    blocked_reason: str | None = Field(default=None, max_length=64)
    mode: Literal["observe", "assist", "direct_control"] = "observe"


class DesktopTakeoverRequest(BaseModel):
    device_id: str = Field(default="", max_length=96)
    reason: str = Field(default="user_takeover", max_length=120)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter(prefix="/api/conversation", tags=["conversation"])
    assert ctx.conversation_coordinator is not None
    coord = ctx.conversation_coordinator

    @router.get("/active")
    async def get_active_conversation() -> dict[str, Any]:
        return {"ok": True, **coord.get_active_snapshot(None)}

    @router.get("/metrics")
    async def get_conversation_metrics() -> dict[str, Any]:
        return {"ok": True, "metrics": coord.metrics.to_dict()}

    @router.get("/streams/health")
    async def get_conversation_stream_health() -> dict[str, Any]:
        return coord.get_stream_health()

    @router.post("/{conversation_id}/wake")
    async def post_conversation_wake(
        conversation_id: str,
        body: ConversationWakeRequest | None = None,
    ) -> dict[str, Any]:
        req = body or ConversationWakeRequest()
        return coord.handle_wake_detected(
            conversation_id=conversation_id,
            client_id=req.client_id,
            surface=req.surface,
            detect_ms=req.detect_ms,
        )

    @router.get("/events")
    async def stream_conversation_events(
        request: Request,
        conversation_id: str | None = Query(default=None),
        since_seq: int = Query(default=0, ge=0),
        client_id: str = Query(default=""),
        surface: str = Query(default="aoi_web"),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        effective_since = since_seq
        if last_event_id and last_event_id.strip().isdigit():
            effective_since = max(effective_since, int(last_event_id.strip()))
        if client_id and conversation_id:
            coord.register_client(conversation_id, client_id=client_id, surface=surface)

        async def _gen() -> AsyncIterator[str]:
            sub_id, backlog, queue = coord.subscribe(
                conversation_id=conversation_id or None,
                since_seq=effective_since,
            )
            try:
                # Initial authoritative snapshot with id cursor so reconnects never lose ordering
                snap = coord.get_active_snapshot(conversation_id)
                snap_seq = int(snap.get("latest_seq") or 0)
                yield f"id: {snap_seq}\n" + _sse_event("conversation.snapshot", snap)
                for ev in backlog:
                    if ev.seq > snap_seq:
                        yield f"id: {ev.seq}\n" + _sse_event(ev.event_type, ev.to_dict())
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"id: {ev.seq}\n" + _sse_event(ev.event_type, ev.to_dict())
                    except asyncio.TimeoutError:
                        yield f": keepalive {json.dumps({'latest_seq': coord._seq})}\n\n"
            finally:
                coord.unsubscribe(sub_id)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/{conversation_id}/state")
    async def get_conversation_state(conversation_id: str) -> dict[str, Any]:
        return {"ok": True, **coord.get_active_snapshot(conversation_id)}

    @router.post("/utterance")
    async def post_conversation_utterance(body: ConversationUtteranceRequest) -> dict[str, Any]:
        return await coord.handle_utterance(
            conversation_id=body.conversation_id,
            raw_transcript=body.raw_transcript,
            client_id=body.client_id,
            surface=body.surface,
            client_capabilities=body.client_capabilities,
            recent_options=body.recent_options,
            asr_confidence=body.asr_confidence,
            asr_alternatives=body.asr_alternatives,
            installed_apps=body.installed_apps,
            foreground_app=body.foreground_app,
            running_apps=body.running_apps,
            registered_protocols=body.registered_protocols,
            origin_device_id=body.origin_device_id,
            device_name=body.device_name,
            operating_system=body.operating_system,
            architecture=body.architecture,
            hostname=body.hostname,
            client_type=body.client_type,
            target_device_id=body.target_device_id,
        )

    @router.post("/{conversation_id}/context/app")
    async def post_app_context_sync(
        conversation_id: str,
        body: AppContextSyncRequest,
    ) -> dict[str, Any]:
        return coord.register_app_context(
            conversation_id=conversation_id,
            app_name=body.app_name,
            action=body.action,
            verified=body.verified,
            foreground_app=body.foreground_app,
            running_apps=body.running_apps,
            registered_protocols=body.registered_protocols,
            source=body.source,
            device_id=body.origin_device_id,
        )

    @router.get("/aliases")
    async def list_pronunciation_aliases() -> dict[str, Any]:
        return {"ok": True, "aliases": coord.alias_store.list_aliases()}

    @router.post("/aliases")
    async def upsert_pronunciation_alias(body: PronunciationAliasRequest) -> dict[str, Any]:
        rec = coord.alias_store.confirm_alias(
            variant=body.variant,
            canonical=body.canonical,
            category=body.category,
            accent_context=body.accent_context,
        )
        if rec is None:
            raise HTTPException(status_code=400, detail="invalid_alias")
        return {"ok": True, "alias": rec.to_dict()}

    @router.delete("/aliases/{variant}")
    async def delete_pronunciation_alias(variant: str) -> dict[str, Any]:
        removed = coord.alias_store.remove_alias(variant)
        return {"ok": True, "removed": removed}

    @router.post("/{conversation_id}/partial")
    async def post_conversation_partial(
        conversation_id: str,
        body: ConversationPartialRequest,
    ) -> dict[str, Any]:
        return coord.ingest_partial_transcript(
            conversation_id,
            partial_text=body.partial_text,
            client_id=body.client_id,
            surface=body.surface,
            first_partial_ms=body.first_partial_ms,
        )

    @router.post("/{conversation_id}/task/{task_id}/observation")
    async def post_task_observation(
        conversation_id: str,
        task_id: str,
        body: ConversationObservationRequest,
    ) -> dict[str, Any]:
        res = await coord.submit_observation(
            conversation_id=conversation_id,
            task_id=task_id,
            step_id=body.step_id,
            observation={
                "ok": body.ok,
                "summary": body.summary,
                "error": body.error,
                "evidence": body.evidence,
            },
            source=body.source,
            device_id=body.device_id,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error") or "observation_rejected")
        return res

    @router.post("/{conversation_id}/task/{task_id}/approval")
    async def post_task_approval(
        conversation_id: str,
        task_id: str,
        body: ConversationApprovalRequest,
    ) -> dict[str, Any]:
        res = await coord.resolve_approval(
            conversation_id,
            task_id,
            step_id=body.step_id,
            approved=body.approved,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error") or "approval_failed")
        return res

    @router.post("/{conversation_id}/task/{task_id}/cancel")
    async def post_task_cancel(
        conversation_id: str,
        task_id: str,
        body: ConversationCancelRequest | None = None,
    ) -> dict[str, Any]:
        req = body or ConversationCancelRequest()
        res = coord.cancel_task(
            conversation_id,
            task_id,
            reason=req.reason,
            cancel_modifications_only=req.cancel_modifications_only,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error") or "task_not_found")
        return res

    @router.post("/{conversation_id}/interrupt")
    async def post_conversation_interrupt(
        conversation_id: str,
        body: ConversationInterruptRequest | None = None,
    ) -> dict[str, Any]:
        req = body or ConversationInterruptRequest()
        return coord.notify_interrupt(
            conversation_id,
            client_id=req.client_id,
            surface=req.surface,
            reason=req.reason,
            barge_in_ms=req.barge_in_ms,
            cancel_task=req.cancel_task,
        )

    @router.post("/{conversation_id}/playback")
    async def post_playback_lifecycle(
        conversation_id: str,
        body: ConversationPlaybackLifecycleRequest,
    ) -> dict[str, Any]:
        return coord.notify_playback_lifecycle(
            conversation_id,
            response_id=body.response_id,
            client_id=body.client_id,
            surface=body.surface,
            state=body.state,
            reason=body.reason,
        )

    @router.post("/{conversation_id}/playback-owner")
    async def post_playback_owner(
        conversation_id: str,
        body: ConversationPlaybackOwnerRequest,
    ) -> dict[str, Any]:
        return coord.set_playback_owner(
            conversation_id,
            client_id=body.client_id,
            surface=body.surface,
        )

    @router.get("/{conversation_id}/desktop/status")
    async def get_desktop_status(conversation_id: str) -> dict[str, Any]:
        st = coord.get_or_create_state(conversation_id)
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "computer_use": coord.hybrid_cu.status_snapshot(device_id=st.origin_device_id or "local"),
        }

    @router.post("/{conversation_id}/desktop/observation")
    async def post_desktop_observation(
        conversation_id: str,
        body: DesktopObservationIngestRequest,
    ) -> dict[str, Any]:
        from hybrid_computer_use import FrameObservation

        st = coord.get_or_create_state(conversation_id)
        obs = FrameObservation.from_desktop_frame_payload(
            body.model_dump(),
            monitor_id=body.monitor_id,
            rect_fingerprint=body.rect_fingerprint,
        )
        coord.hybrid_cu.record_observation(obs, mode=body.mode)
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "computer_use": coord.hybrid_cu.status_snapshot(device_id=st.origin_device_id or "local"),
        }

    @router.post("/{conversation_id}/desktop/takeover")
    async def post_desktop_takeover(
        conversation_id: str,
        body: DesktopTakeoverRequest | None = None,
    ) -> dict[str, Any]:
        req = body or DesktopTakeoverRequest()
        st = coord.get_or_create_state(conversation_id)
        dev = req.device_id or st.origin_device_id or "local"
        released = coord.hybrid_cu.record_takeover(device_id=dev, reason=req.reason)
        return {
            "ok": True,
            "released": released,
            "device_id": dev,
            "computer_use": coord.hybrid_cu.status_snapshot(device_id=dev),
        }

    return router
