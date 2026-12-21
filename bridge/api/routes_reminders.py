"""Canonical Reminder API router (`/api/reminders/*`) — Phase A."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from api.context import AppContext
from pocketdock_repository import PocketDockRepository
from reminder_nlp import ReminderNLPService
from reminder_service import ReminderService, RevisionConflictError
from telephony_ring import TelephonyRingService, verify_twilio_signature


class ReminderCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    description: str = Field(default="", max_length=2000)
    scheduled_at: str | int | float | None = None
    scheduled_at_ms: int | None = Field(default=None, ge=0, le=4_102_444_800_000)
    timezone: str | None = Field(default=None, max_length=64)
    offset_minutes: int = Field(default=0, ge=-10080, le=10080)
    task_id: str | None = Field(default=None, max_length=120)
    event_id: str | None = Field(default=None, max_length=120)
    entity_type: str | None = Field(default=None, max_length=40)
    entity_id: str | None = Field(default=None, max_length=120)
    reminder_type: str = Field(default="one_time", max_length=32)
    category: str = Field(default="personal", max_length=40)
    priority: str = Field(default="normal", max_length=24)
    rrule: str | None = Field(default=None, max_length=200)
    channels: list[str] | None = None
    escalation_policy: list[dict[str, Any]] | None = None
    allow_phone_call: bool = False
    ack_required: bool | None = None
    draft: bool = False
    thread_id: str | None = Field(default=None, max_length=120)
    source_interface: str = Field(default="web", max_length=32)
    idempotency_key: str | None = Field(default=None, max_length=180)
    metadata: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=120)
    parent_reminder_id: str | None = Field(default=None, max_length=120)
    location_key: str | None = Field(default=None, max_length=64)
    context: dict[str, Any] | None = None
    grouping_key: str | None = Field(default=None, max_length=80)


class ReminderUpdateRequest(BaseModel):
    expected_revision: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=240)
    description: str | None = Field(default=None, max_length=2000)
    scheduled_at: str | int | float | None = None
    scheduled_at_ms: int | None = Field(default=None, ge=0, le=4_102_444_800_000)
    timezone: str | None = Field(default=None, max_length=64)
    reminder_type: str | None = Field(default=None, max_length=32)
    category: str | None = Field(default=None, max_length=40)
    priority: str | None = Field(default=None, max_length=24)
    rrule: str | None = Field(default=None, max_length=200)
    channels: list[str] | None = None
    escalation_policy: list[dict[str, Any]] | None = None
    allow_phone_call: bool | None = None
    ack_required: bool | None = None
    muted: bool | None = None
    draft: bool | None = None
    metadata: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=120)
    parent_reminder_id: str | None = Field(default=None, max_length=120)
    location_key: str | None = Field(default=None, max_length=64)
    context: dict[str, Any] | None = None
    grouping_key: str | None = Field(default=None, max_length=80)
    source_interface: str = Field(default="web", max_length=32)


class ReminderUndoRequest(BaseModel):
    previous_state: str = Field(default="due", max_length=24)
    expected_revision: int | None = Field(default=None, ge=1)
    via: str = Field(default="web", max_length=32)


class ReminderPresentationOverrideRequest(BaseModel):
    motion_profile: str | None = Field(default=None, max_length=32)
    sound_cue: str | None = Field(default=None, max_length=24)
    silent: bool | None = None
    shake_repeats: int | None = Field(default=None, ge=0, le=4)
    via: str = Field(default="web", max_length=32)


class ReminderAckRequest(BaseModel):
    via: str = Field(default="web", max_length=32)
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ReminderDismissRequest(BaseModel):
    via: str = Field(default="web", max_length=32)
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ReminderSnoozeRequest(BaseModel):
    minutes: int | None = Field(default=None, ge=1, le=10080)
    until_ms: int | None = Field(default=None, ge=0, le=4_102_444_800_000)
    until_iso: str | None = Field(default=None, max_length=64)
    source_interface: str = Field(default="web", max_length=32)
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ReminderCompleteRequest(BaseModel):
    source_interface: str = "web"
    sync_task: bool = False
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ReminderCancelRequest(BaseModel):
    scope: str = "series"  # series | future | single
    occurrence_date: str | None = None
    source_interface: str = "web"
    expected_revision: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, max_length=160)


class ReminderRecurrenceRequest(BaseModel):
    action: str  # pause | resume | skip_next | modify_future
    rrule: str | None = None
    skip_date: str | None = None
    source_interface: str = "web"


class ReminderBulkRequest(BaseModel):
    reminder_ids: list[str] = Field(..., min_length=1, max_length=100)
    action: str  # ack | dismiss | snooze | complete | cancel
    minutes: int | None = Field(default=None, ge=1, le=10080)
    source_interface: str = "web"


class ReminderSettingsPatchRequest(BaseModel):
    timezone: str | None = None
    quiet_hours: dict[str, Any] | None = None
    default_channels: list[str] | None = None
    default_escalation: list[dict[str, Any]] | None = None
    default_snooze_minutes: int | None = Field(default=None, ge=1, le=240)
    retry_max_attempts: int | None = Field(default=None, ge=1, le=6)
    phone_call_enabled: bool | None = None
    phone_provider: str | None = None
    ring_duration_sec: int | None = Field(default=None, ge=6, le=30)
    max_call_attempts: int | None = Field(default=None, ge=1, le=3)
    retry_interval_sec: int | None = Field(default=None, ge=120, le=3600)
    daily_call_cap: int | None = Field(default=None, ge=1, le=20)
    monthly_call_cap: int | None = Field(default=None, ge=1, le=200)
    call_quiet_hours_policy: str | None = None
    allowed_call_priorities: list[str] | None = None
    answer_counts_as_ack: bool | None = None
    grouping_enabled: bool | None = None
    grouping_window_min: int | None = Field(default=None, ge=1, le=30)
    cross_device_dedup_enabled: bool | None = None
    notification_animation_enabled: bool | None = None
    notch_shake_enabled: bool | None = None
    animation_intensity: str | None = None
    sound_enabled: bool | None = None
    browser_notifications_enabled: bool | None = None
    desktop_notch_enabled: bool | None = None
    telegram_delivery_enabled: bool | None = None
    reduced_motion_override: str | None = None
    severity_attention_overrides: dict[str, Any] | None = None
    source_interface: str = "web"


class ReminderCategoryRequest(BaseModel):
    id: str = Field(..., min_length=1, max_length=40)
    label: str = Field(..., min_length=1, max_length=60)
    color_token: str = "teal"
    default_priority: str = "normal"
    default_channels: list[str] | None = None
    default_escalation: list[dict[str, Any]] | None = None


class ReminderParseNLRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1200)
    thread_id: str | None = None
    timezone: str | None = None
    source_interface: str = "web"
    execute: bool = False


class ReminderEscalationPreviewRequest(BaseModel):
    scheduled_at: str | int | float | None = None
    scheduled_at_ms: int | None = None
    timezone: str | None = None
    escalation_policy: list[dict[str, Any]] = Field(default_factory=list)
    allow_phone_call: bool = False
    priority: str = "normal"
    category: str = "personal"


class PhoneVerifyStartRequest(BaseModel):
    phone_number: str = Field(..., min_length=6, max_length=32)
    consent_confirmed: bool = False


class PhoneVerifyConfirmRequest(BaseModel):
    verification_id: str = Field(..., min_length=4, max_length=64)
    code: str = Field(..., min_length=4, max_length=12)


class PhoneTestRingRequest(BaseModel):
    ring_duration_sec: int | None = Field(default=None, ge=6, le=30)


class CommuteProfileUpsertRequest(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    label: str = Field(..., min_length=1, max_length=120)
    origin_key: str = Field(default="pekayon", max_length=48)
    origin_label: str = Field(default="Home", max_length=120)
    destination_key: str = Field(..., min_length=1, max_length=48)
    destination_label: str = Field(..., min_length=1, max_length=120)
    destination_aliases: list[str] | None = None
    travel_mode: str = Field(default="motorbike", max_length=24)
    baseline_minutes: int = Field(default=40, ge=5, le=360)
    prep_buffer_minutes: int = Field(default=15, ge=0, le=180)
    rain_buffer_minutes: int = Field(default=15, ge=0, le=120)
    enabled: bool = True
    notes: str = Field(default="", max_length=300)


class ContextResolveRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=600)
    timezone: str | None = Field(default=None, max_length=64)
    explicit_arrival_ms: int | None = None


class ConditionRuleCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    trigger_type: str = Field(..., min_length=1, max_length=64)
    condition_config: dict[str, Any] = Field(default_factory=dict)
    task_id: str | None = Field(default=None, max_length=120)
    reminder_id: str | None = Field(default=None, max_length=120)
    evaluate_at_ms: int | None = None
    eval_interval_sec: int = Field(default=900, ge=300, le=86400)
    cooldown_sec: int = Field(default=3600, ge=300, le=604800)
    max_fires: int = Field(default=1, ge=1, le=10)
    ttl_hours: int = Field(default=48, ge=1, le=2160)
    max_freshness_sec: int = Field(default=3600, ge=60, le=86400)
    action_type: str = Field(default="remind", max_length=32)
    action_payload: dict[str, Any] = Field(default_factory=dict)
    source_interface: str = Field(default="web", max_length=32)


class ConditionRulePatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: str | None = Field(default=None, max_length=24)
    eval_interval_sec: int | None = Field(default=None, ge=300, le=86400)
    cooldown_sec: int | None = Field(default=None, ge=300, le=604800)
    max_fires: int | None = Field(default=None, ge=1, le=10)
    condition_config: dict[str, Any] | None = None
    action_payload: dict[str, Any] | None = None


class DependencyAddRequest(BaseModel):
    depends_on_type: str = Field(default="reminder", max_length=24)
    depends_on_id: str = Field(..., min_length=1, max_length=120)
    relation_type: str = Field(default="blocks", max_length=24)
    note: str = Field(default="", max_length=240)


class ChecklistToggleRequest(BaseModel):
    item_id: str | None = Field(default=None, max_length=64)
    label: str | None = Field(default=None, max_length=120)
    done: bool | None = None
    source_interface: str = Field(default="web", max_length=32)


class SuggestionRespondRequest(BaseModel):
    action: str = Field(..., min_length=1, max_length=24)
    source_interface: str = Field(default="web", max_length=32)


class PersonalizationPatchRequest(BaseModel):
    adaptive_suggestions_enabled: bool | None = None
    learning_enabled: bool | None = None
    preferred_snooze_minutes: int | None = Field(default=None, ge=1, le=240)
    lead_time_by_category: dict[str, int] | None = None
    preferred_channels_by_priority: dict[str, list[str]] | None = None
    availability_blocks: list[dict[str, Any]] | None = None


class CommitmentDetectRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1200)
    conversation_id: str | None = Field(default=None, max_length=120)
    source_interface: str = Field(default="web", max_length=32)


class CommitmentPromoteRequest(BaseModel):
    target: str = Field(default="reminder", max_length=24)
    scheduled_at_ms: int | None = None
    title_override: str | None = Field(default=None, max_length=200)
    category: str = Field(default="personal", max_length=40)
    priority: str = Field(default="normal", max_length=24)
    source_interface: str = Field(default="web", max_length=32)


class BriefingPreferencesPatchRequest(BaseModel):
    daily_enabled: bool | None = None
    daily_time: str | None = Field(default=None, max_length=10)
    weekly_enabled: bool | None = None
    weekly_day: str | None = Field(default=None, max_length=10)
    weekly_time: str | None = Field(default=None, max_length=10)
    timezone: str | None = Field(default=None, max_length=64)
    channels: list[str] | None = None
    categories: list[str] | None = None
    max_items_per_section: int | None = Field(default=None, ge=1, le=8)


class BriefingDeliverRequest(BaseModel):
    briefing_type: str = Field(default="daily", max_length=16)
    dry_run: bool = False
    force: bool = False
    respect_quiet_hours: bool = True


class ClientPresenceRequest(BaseModel):
    channel: str = Field(default="web", max_length=24)
    client_id: str | None = Field(default=None, max_length=64)
    focused: bool = True


class SavedViewUpsertRequest(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    name: str = Field(..., min_length=1, max_length=80)
    filters: dict[str, Any] = Field(default_factory=dict)
    is_pinned: bool = True
    sort_order: int = 0


def _get_service(ctx: AppContext) -> ReminderService:
    svc = ctx.reminder_service
    if svc is None:
        svc = ReminderService(connect_fn=ctx.personal_os._connect, lock=ctx.personal_os._lock)
        ctx.reminder_service = svc
    return svc


def _get_commute_planner(ctx: AppContext) -> Any:
    from commute_planner import CommutePlanner

    cp = getattr(ctx, "_commute_planner", None)
    if cp is None:
        svc = _get_service(ctx)
        cp = CommutePlanner(connect_fn=svc._connect, lock=svc._lock)
        setattr(ctx, "_commute_planner", cp)
    return cp


def _get_context_resolver(ctx: AppContext) -> Any:
    from reminder_context import ReminderContextResolver

    cr = getattr(ctx, "_reminder_context_resolver", None)
    if cr is None:
        cr = ReminderContextResolver(
            reminder_service=_get_service(ctx),
            commute_planner=_get_commute_planner(ctx),
            proactive_engine=getattr(ctx, "proactive_engine", None),
            personal_os=getattr(ctx, "personal_os", None),
            ops_engine=getattr(ctx, "ops_engine", None),
            store=getattr(ctx, "store", None),
        )
        setattr(ctx, "_reminder_context_resolver", cr)
    return cr


def _get_condition_engine(ctx: AppContext) -> Any:
    from reminder_conditions import ReminderConditionEngine

    ce = getattr(ctx, "_reminder_condition_engine", None)
    if ce is None:
        ce = ReminderConditionEngine(
            reminder_service=_get_service(ctx),
            proactive_engine=getattr(ctx, "proactive_engine", None),
            ops_engine=getattr(ctx, "ops_engine", None),
            intel_engine=getattr(ctx, "intel_engine", None),
            google_workspace=getattr(ctx, "google_workspace", None),
            personal_os=getattr(ctx, "personal_os", None),
        )
        setattr(ctx, "_reminder_condition_engine", ce)
    return ce


def _get_intelligence_engine(ctx: AppContext) -> Any:
    from reminder_intelligence import ReminderIntelligenceEngine

    ie = getattr(ctx, "_reminder_intelligence_engine", None)
    if ie is None:
        ie = ReminderIntelligenceEngine(
            reminder_service=_get_service(ctx),
            proactive_engine=getattr(ctx, "proactive_engine", None),
            store=getattr(ctx, "store", None),
        )
        setattr(ctx, "_reminder_intelligence_engine", ie)
    return ie


def _get_commitment_inbox(ctx: AppContext) -> Any:
    from commitment_detector import CommitmentInboxService

    ci = getattr(ctx, "_commitment_inbox_service", None)
    if ci is None:
        ci = CommitmentInboxService(
            reminder_service=_get_service(ctx),
            personal_os=getattr(ctx, "personal_os", None),
        )
        setattr(ctx, "_commitment_inbox_service", ci)
    return ci


def _get_briefing_engine(ctx: AppContext) -> Any:
    from reminder_briefing import ReminderBriefingEngine

    be = getattr(ctx, "_reminder_briefing_engine", None)
    if be is None:
        be = ReminderBriefingEngine(
            reminder_service=_get_service(ctx),
            intelligence_engine=_get_intelligence_engine(ctx),
            commitment_inbox=_get_commitment_inbox(ctx),
            proactive_engine=getattr(ctx, "proactive_engine", None),
            ops_engine=getattr(ctx, "ops_engine", None),
            store=getattr(ctx, "store", None),
        )
        setattr(ctx, "_reminder_briefing_engine", be)
    return be


def _get_nlp_service(ctx: AppContext) -> ReminderNLPService:
    nlp = getattr(ctx, "_reminder_nlp_service", None)
    if nlp is None:
        nlp = ReminderNLPService(
            _get_service(ctx),
            proactive_engine=getattr(ctx, "proactive_engine", None),
            context_resolver=_get_context_resolver(ctx),
        )
        setattr(ctx, "_reminder_nlp_service", nlp)
    return nlp


def _get_telephony_service(ctx: AppContext) -> TelephonyRingService:
    tel = getattr(ctx, "telephony_service", None)
    if tel is None:
        with ctx.personal_os._lock:
            tel = getattr(ctx, "telephony_service", None)
            if tel is None:
                tel = TelephonyRingService(
                    _get_service(ctx),
                    workspace_dir=getattr(ctx.store, "workspace_dir", None),
                )
                setattr(ctx, "telephony_service", tel)
    return tel


_PRIVILEGED_TELEPHONY_SETTINGS = frozenset(
    {
        "phone_call_enabled",
        "phone_provider",
        "ring_duration_sec",
        "max_call_attempts",
        "retry_interval_sec",
        "daily_call_cap",
        "monthly_call_cap",
        "call_quiet_hours_policy",
        "allowed_call_priorities",
        "answer_counts_as_ack",
    }
)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter(tags=["reminders"])
    require_auth = ctx.require_auth

    @router.get("/api/reminders", dependencies=[Depends(require_auth)])
    async def list_reminders(
        view: str = Query(default="all"),
        category: str | None = Query(default=None),
        priority: str | None = Query(default=None),
        channel: str | None = Query(default=None),
        task_id: str | None = Query(default=None),
        event_id: str | None = Query(default=None),
        q: str | None = Query(default=None),
        include_muted: bool = Query(default=True),
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=200),
    ) -> dict[str, Any]:
        return _get_service(ctx).list_reminders(
            view=view,
            category=category,
            priority=priority,
            channel=channel,
            task_id=task_id,
            event_id=event_id,
            q=q,
            include_muted=include_muted,
            page=page,
            page_size=page_size,
        )

    @router.post("/api/reminders", dependencies=[Depends(require_auth)])
    async def create_reminder(body: ReminderCreateRequest) -> dict[str, Any]:
        try:
            return _get_service(ctx).create_reminder(
                title=body.title,
                description=body.description,
                scheduled_at=body.scheduled_at,
                scheduled_at_ms=body.scheduled_at_ms,
                timezone_name=body.timezone,
                offset_minutes=body.offset_minutes,
                task_id=body.task_id,
                event_id=body.event_id,
                entity_type=body.entity_type,
                entity_id=body.entity_id,
                reminder_type=body.reminder_type,
                category=body.category,
                priority=body.priority,
                rrule=body.rrule,
                channels=body.channels,
                escalation_policy=body.escalation_policy,
                allow_phone_call=body.allow_phone_call,
                ack_required=body.ack_required,
                draft=body.draft,
                thread_id=body.thread_id,
                source_interface=body.source_interface,
                idempotency_key=body.idempotency_key,
                metadata=body.metadata,
                project_id=body.project_id,
                parent_reminder_id=body.parent_reminder_id,
                location_key=body.location_key,
                context=body.context,
                grouping_key=body.grouping_key,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/settings", dependencies=[Depends(require_auth)])
    async def get_reminder_settings() -> dict[str, Any]:
        return {"ok": True, "settings": _get_service(ctx).get_settings()}

    @router.patch("/api/reminders/settings", dependencies=[Depends(require_auth)])
    async def patch_reminder_settings(
        body: ReminderSettingsPatchRequest,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        patch = body.model_dump(exclude_unset=True)
        if any(k in _PRIVILEGED_TELEPHONY_SETTINGS for k in patch.keys()):
            await ctx.require_privileged(request, authorization)
        source = str(patch.pop("source_interface", "web"))
        try:
            settings = _get_service(ctx).update_settings(patch, source_interface=source)
            return {"ok": True, "settings": settings}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/categories", dependencies=[Depends(require_auth)])
    async def get_reminder_categories() -> dict[str, Any]:
        return {"ok": True, "categories": _get_service(ctx).list_categories()}

    @router.post("/api/reminders/categories", dependencies=[Depends(require_auth)])
    async def upsert_reminder_category(body: ReminderCategoryRequest) -> dict[str, Any]:
        try:
            cat = _get_service(ctx).upsert_category(
                category_id=body.id,
                label=body.label,
                color_token=body.color_token,
                default_priority=body.default_priority,
                default_channels=body.default_channels,
                default_escalation=body.default_escalation,
            )
            return {"ok": True, "category": cat}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/diagnostics", dependencies=[Depends(require_auth)])
    async def get_reminder_diagnostics() -> dict[str, Any]:
        diag = _get_service(ctx).get_diagnostics()
        diag["last_scheduler_loop_error"] = getattr(ctx, "_last_scheduler_loop_error", None)
        return diag

    @router.get("/api/reminders/events", dependencies=[Depends(require_auth)])
    async def list_reminder_events(
        since_seq: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        svc = _get_service(ctx)
        events = svc.list_events_since(since_seq=since_seq, limit=limit)
        return {"ok": True, "events": events, "latest_seq": svc.get_latest_event_seq()}

    @router.get("/api/reminders/stream", dependencies=[Depends(require_auth)])
    async def stream_reminder_events(
        request: Request,
        since_seq: int | None = Query(default=None, ge=0),
        client: str = Query(default="web"),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        heartbeat_sec: float = Query(default=25.0, ge=1.0, le=120.0),
        max_events: int | None = Query(default=None, ge=1, le=500),
    ) -> StreamingResponse:
        """
        Real-time cross-platform reminder synchronization stream (SSE).

        Replays missed events from `pos_reminder_events` using `Last-Event-ID` or
        `?since_seq=`, then pushes live canonical mutations across Web, Desktop,
        Chat, PocketDock, and Telegram with monotonic `id: <seq>` cursors.
        """
        svc = _get_service(ctx)
        header_seq = int(str(last_event_id).strip()) if (last_event_id and str(last_event_id).strip().isdigit()) else None
        if header_seq is not None and (since_seq is None or since_seq == 0):
            cursor = header_seq
        elif since_seq is not None:
            cursor = int(since_seq)
        else:
            cursor = 0

        client_kind = (client or "web").strip().lower()
        if client_kind not in ("web", "desktop", "client"):
            client_kind = "web"

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        overflowed = False

        def _on_event(ev: dict[str, Any]) -> None:
            def _enqueue() -> None:
                nonlocal overflowed
                if queue.full():
                    overflowed = True
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(ev)
                except asyncio.QueueFull:
                    overflowed = True

            try:
                loop.call_soon_threadsafe(_enqueue)
            except RuntimeError:
                pass

        def _fmt_sse(event_name: str, data: dict[str, Any], event_seq: int | None = None) -> str:
            lines: list[str] = []
            if event_seq is not None and event_seq > 0:
                lines.append(f"id: {event_seq}")
            lines.append(f"event: {event_name}")
            lines.append(f"data: {json.dumps(data, ensure_ascii=False, default=str)}")
            return "\n".join(lines) + "\n\n"

        async def _generator() -> AsyncIterator[str]:
            nonlocal overflowed
            sent_count = 0
            last_sent_seq = cursor
            unsubscribe = svc.subscribe(_on_event, client_kind=client_kind)
            try:
                # 1. Paginate replay cleanly so >250 missed events are never skipped
                latest_seq = svc.get_latest_event_seq()
                first_batch = svc.list_events_since(since_seq=cursor, limit=250)
                yield _fmt_sse(
                    "sync_ready",
                    {
                        "ok": True,
                        "since_seq": cursor,
                        "replayed_count": len(first_batch),
                        "latest_seq": latest_seq,
                    },
                )
                batch = first_batch
                while batch:
                    for ev in batch:
                        seq = int(ev.get("seq") or 0)
                        if seq <= last_sent_seq:
                            continue
                        last_sent_seq = seq
                        yield _fmt_sse(str(ev.get("event_type") or "updated"), ev, event_seq=seq)
                        sent_count += 1
                        if max_events is not None and sent_count >= max_events:
                            return
                    if len(batch) < 250:
                        break
                    batch = svc.list_events_since(since_seq=last_sent_seq, limit=250)

                # 2. Stream live events with keepalive heartbeats & overflow signaling
                while True:
                    if await request.is_disconnected():
                        break
                    if overflowed:
                        overflowed = False
                        yield _fmt_sse(
                            "resync_required",
                            {"reason": "queue_overflow", "latest_seq": svc.get_latest_event_seq()},
                        )
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=heartbeat_sec)
                    except asyncio.TimeoutError:
                        yield _fmt_sse("heartbeat", {"latest_seq": svc.get_latest_event_seq()})
                        continue
                    seq = int(ev.get("seq") or 0)
                    if seq and seq <= last_sent_seq:
                        continue
                    if seq:
                        last_sent_seq = seq
                    yield _fmt_sse(str(ev.get("event_type") or "updated"), ev, event_seq=seq or None)
                    sent_count += 1
                    if max_events is not None and sent_count >= max_events:
                        return
            finally:
                unsubscribe()

        return StreamingResponse(
            _generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "Content-Encoding": "identity",
                "X-Accel-Buffering": "no",
            },
        )

    @router.post("/api/reminders/parse-nl", dependencies=[Depends(require_auth)])
    async def parse_nl_reminder(body: ReminderParseNLRequest) -> dict[str, Any]:
        """Parse Indonesian/English/code-switched natural-language reminder intent and optionally execute."""
        return _get_nlp_service(ctx).parse_and_execute(
            body.text,
            thread_id=body.thread_id,
            timezone_name=body.timezone,
            source_interface=body.source_interface,
            execute=body.execute,
        )

    @router.post("/api/reminders/escalation-preview", dependencies=[Depends(require_auth)])
    async def preview_reminder_escalation(body: ReminderEscalationPreviewRequest) -> dict[str, Any]:
        """Return exact wall-clock step schedule and honest gating status for an escalation policy."""
        tel_status = _get_telephony_service(ctx).get_phone_status()
        return _get_service(ctx).preview_escalation(
            scheduled_at=body.scheduled_at,
            scheduled_at_ms=body.scheduled_at_ms,
            timezone_name=body.timezone,
            escalation_policy=body.escalation_policy,
            allow_phone_call=body.allow_phone_call,
            priority=body.priority,
            category=body.category,
            telephony_status=tel_status,
        )

    @router.get("/api/reminders/phone/status", dependencies=[Depends(require_auth)])
    async def get_phone_ring_status() -> dict[str, Any]:
        """Return masked phone verification state, caps, provider readiness, and carrier note (never exposes secrets)."""
        return _get_telephony_service(ctx).get_phone_status()

    @router.post("/api/reminders/phone/verify/start", dependencies=[Depends(require_auth)])
    async def start_phone_verification(
        body: PhoneVerifyStartRequest,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        await ctx.require_privileged(request, authorization)
        tel = _get_telephony_service(ctx)

        def _send_code_tg(text: str) -> dict[str, Any]:
            if ctx.ops_engine is None or not hasattr(ctx.ops_engine, "_telegram_creds"):
                return {"ok": False}
            creds = ctx.ops_engine._telegram_creds()
            tok = str(creds[0] or "").strip() if len(creds) >= 1 else ""
            chat = str(creds[1] or "").strip() if len(creds) >= 2 else ""
            if not tok or not chat:
                return {"ok": False}
            import httpx as _httpx

            try:
                r = _httpx.post(
                    f"https://api.telegram.org/bot{tok}/sendMessage",
                    json={"chat_id": chat, "text": text, "parse_mode": "HTML"},
                    timeout=8.0,
                )
                return {"ok": r.status_code == 200 and r.json().get("ok") is True}
            except Exception:
                return {"ok": False}

        try:
            return await asyncio.to_thread(
                tel.start_phone_verification,
                body.phone_number,
                consent_confirmed=body.consent_confirmed,
                deliver_code_fn=_send_code_tg,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/phone/verify/confirm", dependencies=[Depends(require_auth)])
    async def confirm_phone_verification(
        body: PhoneVerifyConfirmRequest,
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        await ctx.require_privileged(request, authorization)
        try:
            return _get_telephony_service(ctx).confirm_phone_verification(body.verification_id, body.code)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/phone/revoke", dependencies=[Depends(require_auth)])
    async def revoke_verified_phone(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        await ctx.require_privileged(request, authorization)
        return _get_telephony_service(ctx).revoke_verified_phone()

    @router.post("/api/reminders/phone/test-ring", dependencies=[Depends(require_auth)])
    async def trigger_phone_test_ring(
        request: Request,
        body: PhoneTestRingRequest | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        await ctx.require_privileged(request, authorization)
        req = body or PhoneTestRingRequest()
        return await asyncio.to_thread(
            _get_telephony_service(ctx).trigger_wake_ring,
            reminder=None,
            ring_duration_sec=req.ring_duration_sec,
            is_test_ring=True,
        )

    @router.post("/api/reminders/telephony/twilio/webhook")
    async def twilio_status_webhook(
        request: Request,
        x_twilio_signature: str | None = Header(default=None, alias="X-Twilio-Signature"),
    ) -> dict[str, Any]:
        """
        Twilio StatusCallback webhook.
        Strictly fails closed (HTTP 403) before reading body when TWILIO_AUTH_TOKEN or
        X-Twilio-Signature is missing, and enforces a strict 64 KB body limit.
        """
        import os as _os
        from urllib.parse import parse_qsl as _parse_qsl

        tel = _get_telephony_service(ctx)
        auth_token = (
            tel.provider.get_auth_token()
            if hasattr(tel.provider, "get_auth_token")
            else _os.getenv("TWILIO_AUTH_TOKEN", "").strip()
        )
        if not auth_token or not (x_twilio_signature or "").strip():
            raise HTTPException(status_code=403, detail="Invalid or unconfigured Twilio webhook signature")

        # Bound request body strictly to 64 KB to prevent unauthenticated OOM DoS
        max_bytes = 65_536
        cl_header = request.headers.get("content-length", "")
        if cl_header.isdigit() and int(cl_header) > max_bytes:
            raise HTTPException(status_code=413, detail="Webhook payload exceeds 64 KB limit")
        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in request.stream():
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                raise HTTPException(status_code=413, detail="Webhook payload exceeds 64 KB limit")
            chunks.append(chunk)
        try:
            raw_body = b"".join(chunks).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise HTTPException(status_code=400, detail="Invalid UTF-8 webhook body") from exc

        params = {str(k): str(v) for k, v in _parse_qsl(raw_body, keep_blank_values=True)}
        # Reconstruct public callback URL (preserving query string!) when behind reverse proxy
        public_base = _os.getenv("AOI_PUBLIC_BASE_URL", "").strip().rstrip("/")
        candidate_urls = [str(request.url)]
        if public_base:
            q_suffix = f"?{request.url.query}" if request.url.query else ""
            candidate_urls.insert(0, f"{public_base}{request.url.path}{q_suffix}")
        sig_valid = any(
            verify_twilio_signature(u, params, x_twilio_signature, auth_token)
            for u in candidate_urls
        )
        if not sig_valid:
            raise HTTPException(status_code=403, detail="Invalid or unconfigured Twilio webhook signature")
        res = tel.handle_twilio_status_callback(params)
        if res.get("fallback_required") and res.get("reminder_id") and res["reminder_id"] != "__test_ring__":
            rem = _get_service(ctx).get_reminder(str(res["reminder_id"]))
            if rem and ctx.ops_engine is not None and hasattr(ctx.ops_engine, "_telegram_creds"):
                creds = ctx.ops_engine._telegram_creds()
                tok = str(creds[0] or "").strip() if len(creds) >= 1 else ""
                chat = str(creds[1] or "").strip() if len(creds) >= 2 else ""
                if tok and chat:
                    import html as _html
                    import httpx as _httpx

                    def _post_tg_fallback() -> None:
                        try:
                            _httpx.post(
                                f"https://api.telegram.org/bot{tok}/sendMessage",
                                json={
                                    "chat_id": chat,
                                    "text": (
                                        f"⚠️ <b>Phone Wake-Up Ring Failed</b> ({_html.escape(str(res.get('provider_status') or 'failed'))})\n"
                                        f"Fallback alert for: <b>{_html.escape(str(rem.get('title') or 'Reminder'))}</b>"
                                    ),
                                    "parse_mode": "HTML",
                                },
                                timeout=8.0,
                            )
                        except Exception:
                            pass

                    await asyncio.to_thread(_post_tg_fallback)
        return res

    @router.post("/api/reminders/bulk", dependencies=[Depends(require_auth)])
    async def bulk_reminder_action(body: ReminderBulkRequest) -> dict[str, Any]:
        try:
            return _get_service(ctx).bulk_action(
                body.reminder_ids,
                action=body.action,
                minutes=body.minutes,
                source_interface=body.source_interface,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/dlq/{dlq_id}/requeue", dependencies=[Depends(require_auth)])
    async def requeue_reminder_dlq(dlq_id: str) -> dict[str, Any]:
        res = _get_service(ctx).requeue_dead_letter(dlq_id)
        if not res.get("ok"):
            err_msg = str(res.get("error") or "Dead-letter entry not found")
            status_code = 422 if "terminal state" in err_msg or "already requeued" in err_msg else 404
            raise HTTPException(status_code=status_code, detail=err_msg)
        return res

    # ── Phase N1: Commute Profiles & Context Resolution ───────────────────────

    @router.get("/api/reminders/commute-profiles", dependencies=[Depends(require_auth)])
    async def list_commute_profiles() -> dict[str, Any]:
        return {"ok": True, "profiles": _get_commute_planner(ctx).list_profiles(include_disabled=True)}

    @router.post("/api/reminders/commute-profiles", dependencies=[Depends(require_auth)])
    async def upsert_commute_profile(body: CommuteProfileUpsertRequest) -> dict[str, Any]:
        try:
            prof = _get_commute_planner(ctx).upsert_profile(
                profile_id=body.id,
                label=body.label,
                origin_key=body.origin_key,
                origin_label=body.origin_label,
                destination_key=body.destination_key,
                destination_label=body.destination_label,
                destination_aliases=body.destination_aliases,
                travel_mode=body.travel_mode,
                baseline_minutes=body.baseline_minutes,
                prep_buffer_minutes=body.prep_buffer_minutes,
                rain_buffer_minutes=body.rain_buffer_minutes,
                enabled=body.enabled,
                notes=body.notes,
            )
            return {"ok": True, "profile": prof}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/reminders/commute-profiles/{profile_id}", dependencies=[Depends(require_auth)])
    async def delete_commute_profile(profile_id: str) -> dict[str, Any]:
        deleted = _get_commute_planner(ctx).delete_profile(profile_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Commute profile '{profile_id}' not found")
        return {"ok": True, "deleted": True, "profile_id": profile_id}

    @router.post("/api/reminders/context-resolve", dependencies=[Depends(require_auth)])
    async def resolve_reminder_context(body: ContextResolveRequest) -> dict[str, Any]:
        return _get_context_resolver(ctx).resolve_context(
            body.text,
            timezone_name=body.timezone or _get_service(ctx).get_settings().get("timezone", "Asia/Jakarta"),
            explicit_arrival_ms=body.explicit_arrival_ms,
        )

    # ── Phase N2: Unified Conditional Rules ───────────────────────────────────

    @router.get("/api/reminders/conditions", dependencies=[Depends(require_auth)])
    async def list_condition_rules(
        status: str | None = Query(default=None),
        trigger_type: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {"ok": True, "rules": _get_condition_engine(ctx).list_rules(status=status, trigger_type=trigger_type)}

    @router.post("/api/reminders/conditions", dependencies=[Depends(require_auth)])
    async def create_condition_rule(body: ConditionRuleCreateRequest) -> dict[str, Any]:
        try:
            return _get_condition_engine(ctx).create_rule(
                title=body.title,
                trigger_type=body.trigger_type,
                condition_config=body.condition_config,
                task_id=body.task_id,
                reminder_id=body.reminder_id,
                evaluate_at_ms=body.evaluate_at_ms,
                eval_interval_sec=body.eval_interval_sec,
                cooldown_sec=body.cooldown_sec,
                max_fires=body.max_fires,
                ttl_hours=body.ttl_hours,
                max_freshness_sec=body.max_freshness_sec,
                action_type=body.action_type,
                action_payload=body.action_payload,
                source_interface=body.source_interface,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/conditions/evaluate", dependencies=[Depends(require_auth)])
    async def evaluate_condition_rules_now() -> dict[str, Any]:
        return await asyncio.to_thread(_get_condition_engine(ctx).evaluate_due_rules)

    @router.patch("/api/reminders/conditions/{rule_id}", dependencies=[Depends(require_auth)])
    async def patch_condition_rule(rule_id: str, body: ConditionRulePatchRequest) -> dict[str, Any]:
        try:
            return _get_condition_engine(ctx).update_rule(rule_id, body.model_dump(exclude_unset=True))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/reminders/conditions/{rule_id}", dependencies=[Depends(require_auth)])
    async def delete_condition_rule(rule_id: str) -> dict[str, Any]:
        deleted = _get_condition_engine(ctx).delete_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Condition rule '{rule_id}' not found")
        return {"ok": True, "deleted": True, "rule_id": rule_id}

    @router.get("/api/reminders/conditions/{rule_id}/evaluations", dependencies=[Depends(require_auth)])
    async def list_condition_evaluations(rule_id: str, limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "evaluations": _get_condition_engine(ctx).list_evaluations(rule_id, limit=limit)}

    # ── Phase N3: Adaptive Suggestions, Conflicts & Personalization ───────────

    @router.get("/api/reminders/suggestions", dependencies=[Depends(require_auth)])
    async def list_adaptive_suggestions(status: str = Query(default="pending")) -> dict[str, Any]:
        ie = _get_intelligence_engine(ctx)
        pers = ie.get_personalization()
        return {
            "ok": True,
            "enabled": pers["adaptive_suggestions_enabled"],
            "suggestions": ie.list_suggestions(status=status),
        }

    @router.post("/api/reminders/suggestions/analyze", dependencies=[Depends(require_auth)])
    async def analyze_adaptive_suggestions() -> dict[str, Any]:
        return await asyncio.to_thread(_get_intelligence_engine(ctx).analyze_and_generate_suggestions)

    @router.post("/api/reminders/suggestions/{suggestion_id}/respond", dependencies=[Depends(require_auth)])
    async def respond_adaptive_suggestion(suggestion_id: str, body: SuggestionRespondRequest) -> dict[str, Any]:
        try:
            return _get_intelligence_engine(ctx).respond_to_suggestion(
                suggestion_id,
                action=body.action,
                source_interface=body.source_interface,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/conflicts", dependencies=[Depends(require_auth)])
    async def get_schedule_conflicts(horizon_days: int = Query(default=7, ge=1, le=30)) -> dict[str, Any]:
        return {"ok": True, "conflicts": _get_intelligence_engine(ctx).detect_schedule_conflicts(horizon_days=horizon_days)}

    @router.get("/api/reminders/personalization", dependencies=[Depends(require_auth)])
    async def get_reminder_personalization() -> dict[str, Any]:
        return {"ok": True, "personalization": _get_intelligence_engine(ctx).get_personalization()}

    @router.patch("/api/reminders/personalization", dependencies=[Depends(require_auth)])
    async def patch_reminder_personalization(body: PersonalizationPatchRequest) -> dict[str, Any]:
        updated = _get_intelligence_engine(ctx).update_personalization(body.model_dump(exclude_unset=True))
        return {"ok": True, "personalization": updated}

    @router.delete("/api/reminders/personalization", dependencies=[Depends(require_auth)])
    async def reset_reminder_personalization() -> dict[str, Any]:
        return {"ok": True, "personalization": _get_intelligence_engine(ctx).reset_personalization()}

    # ── Phase N4: Conversational Commitment Inbox & Briefings ─────────────────

    @router.get("/api/reminders/inbox", dependencies=[Depends(require_auth)])
    async def list_commitment_inbox(status: str = Query(default="pending")) -> dict[str, Any]:
        return {"ok": True, "items": _get_commitment_inbox(ctx).list_inbox(status=status)}

    @router.post("/api/reminders/inbox/detect", dependencies=[Depends(require_auth)])
    async def detect_commitment_inbox(body: CommitmentDetectRequest) -> dict[str, Any]:
        return _get_commitment_inbox(ctx).detect_and_stage(
            body.text,
            conversation_id=body.conversation_id,
            source_interface=body.source_interface,
        )

    @router.post("/api/reminders/inbox/{item_id}/promote", dependencies=[Depends(require_auth)])
    async def promote_commitment_item(item_id: str, body: CommitmentPromoteRequest) -> dict[str, Any]:
        try:
            return _get_commitment_inbox(ctx).promote_item(
                item_id,
                target=body.target,
                scheduled_at_ms=body.scheduled_at_ms,
                title_override=body.title_override,
                category=body.category,
                priority=body.priority,
                source_interface=body.source_interface,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/inbox/{item_id}/dismiss", dependencies=[Depends(require_auth)])
    async def dismiss_commitment_item(item_id: str) -> dict[str, Any]:
        try:
            return _get_commitment_inbox(ctx).dismiss_item(item_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/reminders/briefings/daily", dependencies=[Depends(require_auth)])
    async def get_daily_briefing() -> dict[str, Any]:
        return _get_briefing_engine(ctx).compose_daily_briefing()

    @router.get("/api/reminders/briefings/weekly", dependencies=[Depends(require_auth)])
    async def get_weekly_briefing() -> dict[str, Any]:
        return _get_briefing_engine(ctx).compose_weekly_briefing()

    @router.get("/api/reminders/briefings/preferences", dependencies=[Depends(require_auth)])
    async def get_briefing_preferences() -> dict[str, Any]:
        return {"ok": True, "preferences": _get_briefing_engine(ctx).get_preferences()}

    @router.patch("/api/reminders/briefings/preferences", dependencies=[Depends(require_auth)])
    async def patch_briefing_preferences(body: BriefingPreferencesPatchRequest) -> dict[str, Any]:
        return {
            "ok": True,
            "preferences": _get_briefing_engine(ctx).update_preferences(body.model_dump(exclude_unset=True)),
        }

    @router.post("/api/reminders/briefings/deliver", dependencies=[Depends(require_auth)])
    async def deliver_briefing_now(body: BriefingDeliverRequest) -> dict[str, Any]:
        def _send_tg(text: str) -> dict[str, Any]:
            if ctx.ops_engine is None or not hasattr(ctx.ops_engine, "_telegram_creds"):
                return {"ok": False}
            creds = ctx.ops_engine._telegram_creds()
            tok = str(creds[0] or "").strip() if len(creds) >= 1 else ""
            chat = str(creds[1] or "").strip() if len(creds) >= 2 else ""
            if not tok or not chat:
                return {"ok": False}
            import httpx as _httpx

            try:
                r = _httpx.post(
                    f"https://api.telegram.org/bot{tok}/sendMessage",
                    json={"chat_id": chat, "text": text[:4000]},
                    timeout=8.0,
                )
                return {"ok": r.status_code == 200 and r.json().get("ok") is True}
            except Exception:
                return {"ok": False}

        try:
            return await asyncio.to_thread(
                _get_briefing_engine(ctx).deliver_briefing,
                body.briefing_type,
                send_fn=_send_tg,
                dry_run=body.dry_run,
                force=body.force,
                respect_quiet_hours=body.respect_quiet_hours,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/briefings/runs", dependencies=[Depends(require_auth)])
    async def list_briefing_runs(limit: int = Query(default=10, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "runs": _get_briefing_engine(ctx).list_runs(limit=limit)}

    # ── Phase N5: Channel Presence Heartbeats ─────────────────────────────────

    @router.get("/api/reminders/presence", dependencies=[Depends(require_auth)])
    async def get_channel_presence() -> dict[str, Any]:
        return {"ok": True, "presence": _get_service(ctx).get_channel_presence()}

    @router.post("/api/reminders/presence", dependencies=[Depends(require_auth)])
    async def update_channel_presence(body: ClientPresenceRequest) -> dict[str, Any]:
        return {
            "ok": True,
            "presence": _get_service(ctx).record_client_presence(
                body.channel,
                client_id=body.client_id,
                focused=body.focused,
            ),
        }

    # ── Phase N6: Saved Views / Filter Presets ────────────────────────────────

    @router.get("/api/reminders/saved-views", dependencies=[Depends(require_auth)])
    async def list_saved_views() -> dict[str, Any]:
        return {"ok": True, "views": _get_service(ctx).list_saved_views()}

    @router.post("/api/reminders/saved-views", dependencies=[Depends(require_auth)])
    async def upsert_saved_view(body: SavedViewUpsertRequest) -> dict[str, Any]:
        try:
            v = _get_service(ctx).upsert_saved_view(
                view_id=body.id,
                name=body.name,
                filters=body.filters,
                is_pinned=body.is_pinned,
                sort_order=body.sort_order,
            )
            return {"ok": True, "view": v}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/reminders/saved-views/{view_id}", dependencies=[Depends(require_auth)])
    async def delete_saved_view(view_id: str) -> dict[str, Any]:
        deleted = _get_service(ctx).delete_saved_view(view_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Saved view '{view_id}' not found")
        return {"ok": True, "deleted": True, "view_id": view_id}

    @router.get("/api/reminders/missed-summary", dependencies=[Depends(require_auth)])
    async def get_missed_summary(since_ms: int = Query(..., ge=0)) -> dict[str, Any]:
        return _get_service(ctx).get_missed_while_away(since_ms=since_ms)

    @router.get("/api/reminders/{reminder_id}", dependencies=[Depends(require_auth)])
    async def get_reminder(
        reminder_id: str,
        include_attempts: bool = Query(default=True),
        include_events: bool = Query(default=True),
    ) -> dict[str, Any]:
        rem = _get_service(ctx).get_reminder(
            reminder_id,
            include_attempts=include_attempts,
            include_events=include_events,
        )
        if not rem:
            raise HTTPException(status_code=404, detail=f"Reminder '{reminder_id}' not found")
        return {"ok": True, "reminder": rem}

    @router.patch("/api/reminders/{reminder_id}", dependencies=[Depends(require_auth)], response_model=None)
    async def patch_reminder(reminder_id: str, body: ReminderUpdateRequest) -> dict[str, Any] | JSONResponse:
        patch = body.model_dump(exclude_unset=True)
        expected_rev = patch.pop("expected_revision", None)
        source = str(patch.pop("source_interface", "web"))
        try:
            return _get_service(ctx).update_reminder(
                reminder_id,
                patch,
                expected_revision=expected_rev,
                source_interface=source,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "ok": False,
                    "detail": str(exc),
                    "expected_revision": exc.expected_revision,
                    "current": exc.current,
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    def _conflict_response(exc: RevisionConflictError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "ok": False,
                "error": "revision_conflict",
                "detail": str(exc),
                "expected_revision": exc.expected_revision,
                "current": exc.current,
            },
        )

    @router.post("/api/reminders/{reminder_id}/undo", dependencies=[Depends(require_auth)], response_model=None)
    async def undo_reminder(reminder_id: str, body: ReminderUndoRequest) -> dict[str, Any] | JSONResponse:
        try:
            return _get_service(ctx).undo_reminder_action(
                reminder_id,
                previous_state=body.previous_state,
                expected_revision=body.expected_revision,
                via=body.via,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/presentation", dependencies=[Depends(require_auth)])
    async def set_reminder_presentation(
        reminder_id: str,
        body: ReminderPresentationOverrideRequest,
    ) -> dict[str, Any]:
        try:
            return _get_service(ctx).set_presentation_override(
                reminder_id,
                body.model_dump(exclude_none=True, exclude={"via"}),
                via=body.via,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/ack", dependencies=[Depends(require_auth)], response_model=None)
    async def ack_reminder(reminder_id: str, body: ReminderAckRequest | None = None) -> dict[str, Any] | JSONResponse:
        req = body or ReminderAckRequest()
        try:
            return _get_service(ctx).acknowledge_reminder(
                reminder_id,
                via=req.via,
                expected_revision=req.expected_revision,
                idempotency_key=req.idempotency_key,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)

    @router.post("/api/reminders/{reminder_id}/dismiss", dependencies=[Depends(require_auth)], response_model=None)
    async def dismiss_reminder(reminder_id: str, body: ReminderDismissRequest | None = None) -> dict[str, Any] | JSONResponse:
        req = body or ReminderDismissRequest()
        try:
            return _get_service(ctx).dismiss_reminder(
                reminder_id,
                via=req.via,
                expected_revision=req.expected_revision,
                idempotency_key=req.idempotency_key,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)

    @router.post("/api/reminders/{reminder_id}/snooze", dependencies=[Depends(require_auth)], response_model=None)
    async def snooze_reminder(reminder_id: str, body: ReminderSnoozeRequest | None = None) -> dict[str, Any] | JSONResponse:
        req = body or ReminderSnoozeRequest()
        try:
            return _get_service(ctx).snooze_reminder(
                reminder_id,
                minutes=req.minutes,
                until_ms=req.until_ms,
                until_iso=req.until_iso,
                source_interface=req.source_interface,
                expected_revision=req.expected_revision,
                idempotency_key=req.idempotency_key,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/complete", dependencies=[Depends(require_auth)], response_model=None)
    async def complete_reminder(reminder_id: str, body: ReminderCompleteRequest | None = None) -> dict[str, Any] | JSONResponse:
        req = body or ReminderCompleteRequest()
        try:
            result = _get_service(ctx).complete_reminder(
                reminder_id,
                source_interface=req.source_interface,
                expected_revision=req.expected_revision,
                idempotency_key=req.idempotency_key,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)
        if req.sync_task and result["reminder"].get("task_id"):
            tid = str(result["reminder"]["task_id"])
            repo = PocketDockRepository(
                base_url=ctx.pocketdock_url,
                api_key=ctx.pocketdock_key,
                store=ctx.store,
                ops_engine=ctx.ops_engine,
                live_mode=ctx.live_mode,
            )
            listed = await repo.list_tasks()
            match = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == tid), None)
            if match:
                import time as _time

                now_ms = int(_time.time() * 1000)
                updated_task = {**match, "statusName": "DONE", "completedAt": now_ms, "updatedAt": now_ms}
                await repo.push_tasks([updated_task])
                result["synced_task_id"] = tid
        return result

    @router.post("/api/reminders/{reminder_id}/cancel", dependencies=[Depends(require_auth)], response_model=None)
    async def cancel_reminder(reminder_id: str, body: ReminderCancelRequest | None = None) -> dict[str, Any] | JSONResponse:
        req = body or ReminderCancelRequest()
        try:
            return _get_service(ctx).cancel_reminder(
                reminder_id,
                scope=req.scope,
                occurrence_date=req.occurrence_date,
                source_interface=req.source_interface,
                expected_revision=req.expected_revision,
                idempotency_key=req.idempotency_key,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RevisionConflictError as exc:
            return _conflict_response(exc)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/recurrence", dependencies=[Depends(require_auth)])
    async def manage_reminder_recurrence(reminder_id: str, body: ReminderRecurrenceRequest) -> dict[str, Any]:
        try:
            return _get_service(ctx).manage_recurrence(
                reminder_id,
                action=body.action,
                rrule=body.rrule,
                skip_date=body.skip_date,
                source_interface=body.source_interface,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/retry", dependencies=[Depends(require_auth)])
    async def retry_reminder_delivery(reminder_id: str) -> dict[str, Any]:
        try:
            return _get_service(ctx).retry_delivery(reminder_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/reminders/{reminder_id}/dependencies", dependencies=[Depends(require_auth)])
    async def get_reminder_dependencies(reminder_id: str) -> dict[str, Any]:
        try:
            return _get_service(ctx).get_blocking_status(reminder_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/reminders/{reminder_id}/dependencies", dependencies=[Depends(require_auth)])
    async def add_reminder_dependency(reminder_id: str, body: DependencyAddRequest) -> dict[str, Any]:
        try:
            return _get_service(ctx).add_dependency(
                reminder_id,
                depends_on_type=body.depends_on_type,
                depends_on_id=body.depends_on_id,
                relation_type=body.relation_type,
                note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/reminders/{reminder_id}/dependencies/{dep_id}", dependencies=[Depends(require_auth)])
    async def remove_reminder_dependency(reminder_id: str, dep_id: str) -> dict[str, Any]:
        deleted = _get_service(ctx).remove_dependency(reminder_id, dep_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Dependency '{dep_id}' not found")
        return {"ok": True, "deleted": True, "dep_id": dep_id}

    @router.post("/api/reminders/{reminder_id}/checklist", dependencies=[Depends(require_auth)])
    async def toggle_reminder_checklist(reminder_id: str, body: ChecklistToggleRequest) -> dict[str, Any]:
        try:
            return _get_service(ctx).toggle_checklist_item(
                reminder_id,
                item_id=body.item_id,
                label=body.label,
                done=body.done,
                source_interface=body.source_interface,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
