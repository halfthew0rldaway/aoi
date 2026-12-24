"""FastAPI router for AOI Living Personal OS Evolution (`routes_living_os.py`).

Unifies:
- Phase 1: AOI Event Fabric (`/api/living/events`, `/api/living/events/replay`)
- Phase 2: Live Context Token metrics & Provenance (`/api/living/context/summary`)
- Phase 3: Focus / Deep-Work Session lifecycle (`/api/living/focus/*`)
- Phase 4: Real Activity City & Unified Timeline (`/api/living/activity/city`, `/api/living/activity/timeline`)
- Phase 5: Momentum Engine & Workload Forecast (`/api/living/momentum`, `/api/living/forecast`)
- Phase 7: Living Knowledge Connections (`/api/living/connections`)
- Phase 9: Weekly Receipts Digest & Recurring Prompt Chips (`/api/living/receipts/weekly`, `/api/living/prompts`)
- Phase 10: Adaptive Today Dashboard (`/api/living/today`)
- Phase 11: Service Health / Live Pulse accurate probe (`/api/living/health/pulse`)
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.context import AppContext
from event_fabric import AOIEventFabric
from focus_engine import FocusSessionEngine
from personal_os_intelligence import PersonalOSIntelligence
from routines_engine import RoutinesEngine


class RoutineCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    schedule_type: str = Field(default="daily", max_length=24)
    days_of_week: list[str] = Field(default_factory=list)
    target_per_week: int = Field(default=5, ge=1, le=7)
    category: str = Field(default="personal", max_length=32)
    preferred_time: str = Field(default="", max_length=16)
    duration_min: int = Field(default=20, ge=5, le=240)
    linked_project_id: str = Field(default="", max_length=120)
    notes: str = Field(default="", max_length=500)


class RoutinePatchRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=140)
    schedule_type: str | None = Field(default=None, max_length=24)
    days_of_week: list[str] | None = None
    target_per_week: int | None = Field(default=None, ge=1, le=7)
    category: str | None = Field(default=None, max_length=32)
    preferred_time: str | None = Field(default=None, max_length=16)
    duration_min: int | None = Field(default=None, ge=5, le=240)
    linked_project_id: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=500)
    active: bool | None = None


class RoutineCheckinRequest(BaseModel):
    status: str = Field(default="completed", max_length=24)
    date: str | None = Field(default=None, max_length=16)
    note: str = Field(default="", max_length=300)
    source_interface: str = Field(default="web", max_length=32)


class RoutineScheduleBlockRequest(BaseModel):
    start_iso: str = Field(..., min_length=8, max_length=40)
    end_iso: str = Field(default="", max_length=40)
    timezone: str = Field(default="Asia/Jakarta", max_length=80)
    notes: str = Field(default="", max_length=500)


class EventPublishRequest(BaseModel):
    event_type: str = Field(..., min_length=3, max_length=80)
    source: str = Field(default="web", max_length=64)
    entity_type: str = Field(..., min_length=2, max_length=64)
    entity_id: str = Field(..., min_length=1, max_length=160)
    revision: int = Field(default=1, ge=1)
    context: dict[str, Any] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: str | None = Field(default=None, max_length=180)


class FocusStartRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    duration_min: int = Field(default=45, ge=1, le=360)
    project_id: str | None = Field(default=None, max_length=120)
    task_id: str | None = Field(default=None, max_length=120)
    objective: str = Field(default="", max_length=300)
    break_interval_min: int = Field(default=0, ge=0, le=60)
    dnd_enabled: bool = True
    replace_active: bool = False
    source_interface: str = Field(default="web", max_length=32)


class FocusExtendRequest(BaseModel):
    add_minutes: int = Field(default=15, ge=1, le=180)


class KnowledgeConnectionRequest(BaseModel):
    source_type: str = Field(..., min_length=1, max_length=40)
    source_id: str = Field(..., min_length=1, max_length=160)
    relation: str = Field(..., min_length=1, max_length=60)
    target_type: str = Field(..., min_length=1, max_length=40)
    target_id: str = Field(..., min_length=1, max_length=160)
    evidence: str = Field(default="", max_length=400)
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    verification_status: str = Field(default="confirmed", max_length=24)


class PromptShortcutRequest(BaseModel):
    id: str | None = Field(default=None, max_length=64)
    label: str = Field(..., min_length=1, max_length=60)
    prompt: str = Field(..., min_length=1, max_length=2000)
    description: str = Field(default="", max_length=200)
    variables: list[str] = Field(default_factory=list)
    sort_order: int = Field(default=10, ge=0, le=999)


def get_living_services(ctx: AppContext) -> tuple[AOIEventFabric, FocusSessionEngine, PersonalOSIntelligence]:
    """Lazily initialize & attach the shared Event Fabric, Focus Engine & Intelligence facade."""
    pos = ctx.personal_os
    if not hasattr(ctx, "_event_fabric") or ctx._event_fabric is None:
        ef = AOIEventFabric(connect_fn=pos._connect, lock=pos._lock, auto_init=True)
        fe = FocusSessionEngine(connect_fn=pos._connect, lock=pos._lock, event_fabric=ef, auto_init=True)
        pi = PersonalOSIntelligence(
            connect_fn=pos._connect,
            lock=pos._lock,
            event_fabric=ef,
            focus_engine=fe,
            auto_init=True,
        )
        # Attach Event Fabric hook onto ReminderService so every reminder action feeds Activity City & Timeline
        rem_svc = getattr(ctx, "reminder_service", None)
        if rem_svc is not None and hasattr(rem_svc, "attach_event_fabric"):
            rem_svc.attach_event_fabric(ef)
        # Register isolated Personal OS Timeline consumer (failure never corrupts source entity)
        ef.register_consumer(
            "activity_city_index",
            lambda ev: {"indexed": True, "type": ev["event_type"]},
            event_types=(
                "focus_session.completed",
                "task.completed",
                "reminder.completed",
                "github.commit.detected",
                "kulon.submission.detected",
                "project.milestone.completed",
                "knowledge.connection.created",
            ),
        )
        setattr(ctx, "_event_fabric", ef)
        setattr(ctx, "_focus_engine", fe)
        setattr(ctx, "_pos_intelligence", pi)
    return (
        getattr(ctx, "_event_fabric"),
        getattr(ctx, "_focus_engine"),
        getattr(ctx, "_pos_intelligence"),
    )


def get_routines_engine(ctx: AppContext) -> RoutinesEngine:
    ef, _, _ = get_living_services(ctx)
    if not hasattr(ctx, "_routines_engine") or getattr(ctx, "_routines_engine") is None:
        pos = ctx.personal_os
        setattr(
            ctx,
            "_routines_engine",
            RoutinesEngine(connect_fn=pos._connect, lock=pos._lock, event_fabric=ef, auto_init=True),
        )
    return getattr(ctx, "_routines_engine")


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter(tags=["living-os"])

    # ── Phase 1: Event Fabric ─────────────────────────────────────────────────

    @router.get("/api/living/events", dependencies=[Depends(ctx.require_auth)])
    async def list_events(
        event_type: str | None = Query(default=None),
        source: str | None = Query(default=None),
        q: str | None = Query(default=None),
        since_ms: int | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, Any]:
        ef, _, _ = get_living_services(ctx)
        types = [event_type] if event_type else None
        return {
            "ok": True,
            "items": ef.list_events(event_types=types, source=source, q=q, since_ms=since_ms, limit=limit),
            "stats": ef.stats(),
        }

    @router.post("/api/living/events", dependencies=[Depends(ctx.require_auth)])
    async def publish_event(body: EventPublishRequest) -> dict[str, Any]:
        ef, _, _ = get_living_services(ctx)
        try:
            return ef.publish(
                event_type=body.event_type,
                source=body.source,
                entity_type=body.entity_type,
                entity_id=body.entity_id,
                revision=body.revision,
                context=body.context,
                provenance=body.provenance,
                idempotency_key=body.idempotency_key,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/living/events/replay", dependencies=[Depends(ctx.require_auth)])
    async def replay_events() -> dict[str, Any]:
        ef, _, _ = get_living_services(ctx)
        return ef.replay_unprocessed()

    # ── Phase 2 & 11: Live Context Counters & Accurate Service Health ─────────

    @router.get("/api/living/health/pulse", dependencies=[Depends(ctx.require_auth)])
    async def get_live_pulse_health() -> dict[str, Any]:
        ef, _, _ = get_living_services(ctx)
        now_ms = int(time.time() * 1000)
        services: dict[str, dict[str, Any]] = {}

        # Database / Personal OS check
        try:
            ef_stats = ef.stats()
            services["event_fabric"] = {
                "state": "healthy" if not ef_stats["by_status"].get("partial_failed") else "degraded",
                "total_events": ef_stats["total"],
                "failed_consumers": int(ef_stats["by_status"].get("partial_failed") or 0),
                "freshness_ms": now_ms - int(ef_stats["latest_recorded_at_ms"]) if ef_stats["latest_recorded_at_ms"] else None,
            }
        except Exception as exc:
            services["event_fabric"] = {"state": "unavailable", "error": type(exc).__name__}

        # Memory FTS5
        rules_count = 0
        notes_count = 0
        try:
            sb = getattr(ctx, "second_brain", None)
            le = getattr(ctx, "learning_engine", None)
            if le is not None and hasattr(le, "list_personal_facts"):
                rules_count = len(le.list_personal_facts(limit=200) or [])
            if sb is not None and hasattr(sb, "stats"):
                sb_st = sb.stats()
                notes_count = int(sb_st.get("notes") or sb_st.get("total_notes") or 0)
            services["memory_fts5"] = {
                "state": "healthy",
                "indexed_items": rules_count + notes_count,
                "rules_count": rules_count,
                "notes_count": notes_count,
            }
        except Exception as exc:
            services["memory_fts5"] = {"state": "degraded", "error": type(exc).__name__}

        # Reminders / Scheduler
        due_count = 0
        overdue_count = 0
        rem_svc = getattr(ctx, "reminder_service", None)
        if rem_svc is not None:
            try:
                listed = rem_svc.list_reminders(view="active", page_size=200)
                c = listed.get("counts") or {}
                due_count = int(c.get("due") or 0)
                overdue_count = int(c.get("overdue") or 0)
                services["reminders"] = {
                    "state": "healthy",
                    "active": int(c.get("active") or 0),
                    "due": due_count,
                    "overdue": overdue_count,
                }
            except Exception as exc:
                services["reminders"] = {"state": "degraded", "error": type(exc).__name__}
        else:
            services["reminders"] = {"state": "unavailable"}

        # Causal Graph / Knowledge Connections
        edge_count = 0
        try:
            _, _, pi = get_living_services(ctx)
            edge_count = len(pi.list_connections(limit=200))
            services["causal_graph"] = {"state": "healthy", "connections": edge_count}
        except Exception as exc:
            services["causal_graph"] = {"state": "degraded", "error": type(exc).__name__}

        # Aggregate honest state (never claim healthy if a dependency failed!)
        states = [s["state"] for s in services.values()]
        if "unavailable" in states:
            overall = "degraded" if "healthy" in states else "unavailable"
        elif "degraded" in states:
            overall = "degraded"
        else:
            overall = "healthy"

        return {
            "ok": True,
            "state": overall,
            "checked_at_ms": now_ms,
            "services": services,
            "note": "Reflects live dependency checks, not merely process liveness.",
        }

    @router.get("/api/living/context/summary", dependencies=[Depends(ctx.require_auth)])
    async def get_context_token_summary() -> dict[str, Any]:
        """Real live micro-counter data backing the 4 ChatComposer Memphis context tokens."""
        _, _, pi = get_living_services(ctx)
        pulse = await get_live_pulse_health()
        mem_info = pulse["services"].get("memory_fts5") or {}
        rem_info = pulse["services"].get("reminders") or {}
        cg_info = pulse["services"].get("causal_graph") or {}

        # Include PocketDock cached task count when available
        pd_due = int(rem_info.get("due") or 0) + int(rem_info.get("overdue") or 0)
        pd_total = int(rem_info.get("active") or 0)
        try:
            snap = ctx.store.load_snapshot() if hasattr(ctx.store, "load_snapshot") else {}
            tasks = ((snap.get("pocketdock") or {}).get("tasks") or []) if isinstance(snap, dict) else []
            open_tasks = [t for t in tasks if isinstance(t, dict) and str(t.get("statusName") or "").upper() != "DONE"]
            if open_tasks:
                pd_total = len(open_tasks)
        except Exception:
            pass

        return {
            "ok": True,
            "checked_at_ms": pulse["checked_at_ms"],
            "tokens": {
                "memory": {
                    "count": int(mem_info.get("indexed_items") or 0),
                    "label": f"{int(mem_info.get('indexed_items') or 0)}",
                    "state": mem_info.get("state", "unknown"),
                    "metric": "indexed items",
                },
                "pulse": {
                    "count": len(pulse["services"]),
                    "label": str(pulse["state"]),
                    "state": pulse["state"],
                    "metric": "service health",
                },
                "graph": {
                    "count": int(cg_info.get("connections") or 0),
                    "label": f"{int(cg_info.get('connections') or 0)}",
                    "state": cg_info.get("state", "unknown"),
                    "metric": "connections",
                },
                "tasks": {
                    "count": pd_due,
                    "label": f"{pd_due} due" if pd_due > 0 else f"{pd_total} active",
                    "state": rem_info.get("state", "unknown"),
                    "metric": "due items" if pd_due > 0 else "active items",
                },
            },
            "recent_connections": pi.list_connections(limit=5),
        }

    # ── Phase 3: Focus / Deep-Work Sessions ───────────────────────────────────

    @router.get("/api/living/focus", dependencies=[Depends(ctx.require_auth)])
    async def get_focus_state() -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        return {"ok": True, **fe.history_and_summary()}

    @router.get("/api/living/focus/active", dependencies=[Depends(ctx.require_auth)])
    async def get_active_focus() -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        active = fe.get_active()
        return {"ok": True, "active": active, "dnd_active": bool(active and active.get("dnd_active"))}

    @router.post("/api/living/focus/start", dependencies=[Depends(ctx.require_auth)])
    async def start_focus(body: FocusStartRequest) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.start_session(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.post("/api/living/focus/{session_id}/pause", dependencies=[Depends(ctx.require_auth)])
    async def pause_focus(session_id: str) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.pause_session(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/living/focus/{session_id}/resume", dependencies=[Depends(ctx.require_auth)])
    async def resume_focus(session_id: str) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.resume_session(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/living/focus/{session_id}/extend", dependencies=[Depends(ctx.require_auth)])
    async def extend_focus(session_id: str, body: FocusExtendRequest) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.extend_session(session_id, add_minutes=body.add_minutes)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404 if isinstance(exc, KeyError) else 422, detail=str(exc)) from exc

    @router.post("/api/living/focus/{session_id}/complete", dependencies=[Depends(ctx.require_auth)])
    async def complete_focus(session_id: str) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.complete_session(session_id)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404 if isinstance(exc, KeyError) else 422, detail=str(exc)) from exc

    @router.post("/api/living/focus/{session_id}/cancel", dependencies=[Depends(ctx.require_auth)])
    async def cancel_focus(session_id: str) -> dict[str, Any]:
        _, fe, _ = get_living_services(ctx)
        try:
            return fe.cancel_session(session_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── Phase 4: Activity City & Unified Timeline ─────────────────────────────

    @router.post("/api/living/activity/sync", dependencies=[Depends(ctx.require_auth)])
    async def sync_external_activity() -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.sync_external_activity_to_fabric(store=getattr(ctx, "store", None))

    @router.get("/api/living/activity/city", dependencies=[Depends(ctx.require_auth)])
    async def get_activity_city(days: int = Query(default=84, ge=7, le=180)) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.build_activity_city(days=days)

    @router.get("/api/living/activity/timeline", dependencies=[Depends(ctx.require_auth)])
    async def get_activity_timeline(
        days: int = Query(default=14, ge=1, le=120),
        domain: str | None = Query(default=None),
        source: str | None = Query(default=None),
        q: str | None = Query(default=None),
        limit: int = Query(default=80, ge=1, le=200),
    ) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.build_timeline(days=days, domain=domain, source=source, q=q, limit=limit)

    # ── Phase 5: Momentum Engine & Workload Forecast ──────────────────────────

    @router.get("/api/living/momentum", dependencies=[Depends(ctx.require_auth)])
    async def get_momentum() -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.compute_momentum(reminder_service=getattr(ctx, "reminder_service", None))

    @router.get("/api/living/forecast", dependencies=[Depends(ctx.require_auth)])
    async def get_forecast(days_ahead: int = Query(default=7, ge=3, le=14)) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.compute_workload_forecast(
            reminder_service=getattr(ctx, "reminder_service", None),
            days_ahead=days_ahead,
        )

    # ── Phase 7: Living Knowledge Connections ─────────────────────────────────

    @router.get("/api/living/connections", dependencies=[Depends(ctx.require_auth)])
    async def list_connections(entity_id: str | None = Query(default=None)) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return {"ok": True, "connections": pi.list_connections(entity_id=entity_id)}

    @router.post("/api/living/connections", dependencies=[Depends(ctx.require_auth)])
    async def create_connection(body: KnowledgeConnectionRequest) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        try:
            return pi.create_connection(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/living/connections/{edge_id}", dependencies=[Depends(ctx.require_auth)])
    async def remove_connection(edge_id: str) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        if not pi.delete_connection(edge_id):
            raise HTTPException(status_code=404, detail=f"Connection '{edge_id}' not found")
        return {"ok": True, "deleted": True, "id": edge_id}

    # ── Phase 9: Recurring Prompt Chips & Weekly Receipts Digest ──────────────

    @router.get("/api/living/prompts", dependencies=[Depends(ctx.require_auth)])
    async def list_prompts() -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return {"ok": True, "prompts": pi.list_prompt_shortcuts()}

    @router.post("/api/living/prompts", dependencies=[Depends(ctx.require_auth)])
    async def upsert_prompt(body: PromptShortcutRequest) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        try:
            return {
                "ok": True,
                "prompt": pi.upsert_prompt_shortcut(
                    shortcut_id=body.id,
                    label=body.label,
                    prompt=body.prompt,
                    description=body.description,
                    variables=body.variables,
                    sort_order=body.sort_order,
                ),
            }
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/living/prompts/{shortcut_id}", dependencies=[Depends(ctx.require_auth)])
    async def delete_prompt(shortcut_id: str) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        if not pi.delete_prompt_shortcut(shortcut_id):
            raise HTTPException(status_code=404, detail=f"Prompt '{shortcut_id}' not found")
        return {"ok": True, "deleted": True, "id": shortcut_id}

    @router.get("/api/living/receipts/weekly", dependencies=[Depends(ctx.require_auth)])
    async def get_weekly_receipts(force: bool = Query(default=False)) -> dict[str, Any]:
        _, _, pi = get_living_services(ctx)
        return pi.generate_weekly_receipts(
            reminder_service=getattr(ctx, "reminder_service", None),
            token_ledger=getattr(ctx, "token_ledger", None),
            force=force,
        )

    # ── Phase 10: Adaptive Today Dashboard Snapshot ───────────────────────────

    @router.get("/api/living/routines", dependencies=[Depends(ctx.require_auth)])
    async def list_routines(
        include_inactive: bool = Query(default=False),
        date: str | None = Query(default=None),
    ) -> dict[str, Any]:
        re_eng = get_routines_engine(ctx)
        try:
            return re_eng.list_routines(include_inactive=include_inactive, on_date=date)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/living/routines", dependencies=[Depends(ctx.require_auth)])
    async def create_routine(body: RoutineCreateRequest) -> dict[str, Any]:
        re_eng = get_routines_engine(ctx)
        try:
            return {"ok": True, "routine": re_eng.create_routine(**body.model_dump())}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.patch("/api/living/routines/{routine_id}", dependencies=[Depends(ctx.require_auth)])
    async def patch_routine(routine_id: str, body: RoutinePatchRequest) -> dict[str, Any]:
        re_eng = get_routines_engine(ctx)
        try:
            return {"ok": True, "routine": re_eng.update_routine(routine_id, body.model_dump(exclude_none=True))}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/living/routines/{routine_id}", dependencies=[Depends(ctx.require_auth)])
    async def delete_routine(routine_id: str) -> dict[str, Any]:
        re_eng = get_routines_engine(ctx)
        if not re_eng.delete_routine(routine_id):
            raise HTTPException(status_code=404, detail=f"Routine '{routine_id}' not found")
        return {"ok": True, "deleted": True, "id": routine_id}

    @router.post("/api/living/routines/{routine_id}/checkin", dependencies=[Depends(ctx.require_auth)])
    async def checkin_routine(routine_id: str, body: RoutineCheckinRequest) -> dict[str, Any]:
        re_eng = get_routines_engine(ctx)
        try:
            routine = re_eng.checkin(
                routine_id,
                status=body.status,
                log_date=body.date,
                note=body.note,
                source_interface=body.source_interface,
            )
            return {"ok": True, "routine": routine}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/living/routines/{routine_id}/schedule-block", dependencies=[Depends(ctx.require_auth)])
    async def schedule_routine_block(routine_id: str, body: RoutineScheduleBlockRequest) -> dict[str, Any]:
        """Explicit opt-in: schedule a routine as a calendar time block."""
        re_eng = get_routines_engine(ctx)
        routine = re_eng.get_routine(routine_id)
        if routine is None:
            raise HTTPException(status_code=404, detail=f"Routine '{routine_id}' not found")
        end_iso = body.end_iso
        if not end_iso:
            try:
                from datetime import datetime as _dt, timedelta as _td
                start_dt = _dt.fromisoformat(body.start_iso.replace("Z", "+00:00"))
                end_iso = (start_dt + _td(minutes=int(routine.get("duration_min") or 20))).isoformat(timespec="seconds")
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid start_iso") from exc
        try:
            evt = ctx.proactive_engine.add_calendar_event(
                title=routine["title"],
                start_iso=body.start_iso,
                end_iso=end_iso,
                notes=body.notes or f"Scheduled routine ({routine['category']})",
                timezone_name=body.timezone,
                block_category=routine["category"],
                project_id=routine.get("linked_project_id") or None,
            )
            return {"ok": True, "event": evt, "routine_id": routine_id}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/living/today", dependencies=[Depends(ctx.require_auth)])
    async def get_today_snapshot() -> dict[str, Any]:
        _, fe, pi = get_living_services(ctx)
        re_eng = get_routines_engine(ctx)
        active_focus = fe.get_active()
        momentum = pi.compute_momentum(reminder_service=getattr(ctx, "reminder_service", None))
        forecast = pi.compute_workload_forecast(reminder_service=getattr(ctx, "reminder_service", None), days_ahead=5)
        pulse = await get_live_pulse_health()
        routines_snapshot = re_eng.list_routines()
        today_str = routines_snapshot["date"]
        calendar_today: list[dict[str, Any]] = []
        try:
            all_evts = ctx.proactive_engine.list_calendar_events()
            calendar_today = [e for e in all_evts if str(e.get("start_iso") or "").startswith(today_str)]
        except Exception:
            pass

        overdue_items: list[dict[str, Any]] = []
        upcoming_items: list[dict[str, Any]] = []
        rem_svc = getattr(ctx, "reminder_service", None)
        if rem_svc is not None:
            try:
                overdue_items = (rem_svc.list_reminders(view="overdue", page_size=5).get("items") or [])[:5]
                upcoming_items = (rem_svc.list_reminders(view="upcoming", page_size=5).get("items") or [])[:5]
            except Exception:
                pass

        # Honest suggested next action based strictly on live state
        if overdue_items:
            suggested = {
                "kind": "overdue_reminder",
                "title": f"Review overdue: {overdue_items[0].get('title')}",
                "entity_id": overdue_items[0].get("id"),
            }
        elif active_focus:
            suggested = {
                "kind": "focus_active",
                "title": f"Continue focus: {active_focus.get('title')}",
                "entity_id": active_focus.get("id"),
            }
        elif upcoming_items:
            suggested = {
                "kind": "upcoming_reminder",
                "title": f"Prepare for: {upcoming_items[0].get('title')}",
                "entity_id": upcoming_items[0].get("id"),
            }
        else:
            suggested = None

        return {
            "ok": True,
            "active_focus": active_focus,
            "overdue_reminders": overdue_items,
            "upcoming_reminders": upcoming_items,
            "momentum_metrics": momentum["metrics"],
            "observations": momentum["observations"],
            "forecast_5d": forecast["days"],
            "service_health": pulse["state"],
            "suggested_next_action": suggested,
            "routines_summary": routines_snapshot["summary"],
            "routines": routines_snapshot["routines"],
            "calendar_events_today": calendar_today,
        }

    return router
