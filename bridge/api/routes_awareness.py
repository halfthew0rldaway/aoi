"""Domain APIRouter module: routes_awareness (Operational Self-Awareness, Manifest, Capabilities & Changelog)."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from api.context import AppContext
from desktop_activity import get_desktop_activity_engine
from desktop_context import get_desktop_context_hub


def reconcile_ctx(ctx: AppContext, *, trigger: str = "manual", route_paths: list[str] | None = None) -> dict[str, Any]:
    """Run deterministic self-awareness reconciliation against all attached AOI engines."""
    assert ctx.system_awareness is not None
    return ctx.system_awareness.reconcile(
        trigger=trigger,
        route_paths=route_paths,
        control_center=ctx.control_center,
        openclaw_bridge=ctx.openclaw_bridge,
        vault_engine=ctx.vault_engine,
        beam_engine=ctx.beam_engine,
        automation_hub=ctx.automation_hub,
        google_workspace=ctx.google_workspace,
        vector_engine=ctx.vector_engine,
        intel_engine=ctx.intel_engine,
        compute_mesh=ctx.compute_mesh,
        learning_engine=ctx.learning_engine,
    )


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth

    @router.get("/api/awareness/overview", dependencies=[Depends(require_auth)])
    async def get_awareness_overview() -> dict[str, Any]:
        assert ctx.system_awareness is not None
        if ctx.system_awareness.get_current_manifest() is None:
            await asyncio.to_thread(reconcile_ctx, ctx, trigger="lazy_overview")
        return await asyncio.to_thread(ctx.system_awareness.get_overview)

    @router.get("/api/awareness/changelog", dependencies=[Depends(require_auth)])
    async def get_awareness_changelog(
        limit: int = Query(default=30, ge=1, le=100),
        change_type: str = Query(default=""),
    ) -> dict[str, Any]:
        assert ctx.system_awareness is not None
        entries = await asyncio.to_thread(
            ctx.system_awareness.list_changelog,
            limit=limit,
            change_type=change_type.strip(),
        )
        return {"ok": True, "count": len(entries), "entries": entries}

    @router.post("/api/awareness/refresh", dependencies=[Depends(require_auth)])
    async def refresh_awareness(trigger: str = Query(default="manual_refresh")) -> dict[str, Any]:
        assert ctx.system_awareness is not None
        res = await asyncio.to_thread(reconcile_ctx, ctx, trigger=trigger[:40] or "manual_refresh")
        overview = await asyncio.to_thread(ctx.system_awareness.get_overview)
        return {
            "ok": bool(res.get("ok")),
            "changes_detected": res.get("changes_detected", 0),
            "error": res.get("error", ""),
            **overview,
        }

    @router.post("/api/desktop/context", dependencies=[Depends(require_auth)])
    async def post_desktop_context(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        if not hub.allow_rate("context", limit=90, window_sec=60.0):
            raise HTTPException(status_code=429, detail="Desktop context rate limit exceeded.")
        corr_id = (request.headers.get("X-Correlation-Id") or uuid.uuid4().hex[:12])[:64]
        response.headers["X-Correlation-Id"] = corr_id
        snap = await asyncio.to_thread(hub.update_context, body)
        return {"ok": True, "correlationId": corr_id, "desktop": snap}

    @router.get("/api/desktop/context", dependencies=[Depends(require_auth)])
    async def get_desktop_context() -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        snap = await asyncio.to_thread(hub.get_snapshot)
        return {"ok": True, "desktop": snap}

    @router.get("/api/desktop/sync/bundle", dependencies=[Depends(require_auth)])
    async def get_desktop_sync_bundle(request: Request, response: Response) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        corr_id = (request.headers.get("X-Correlation-Id") or uuid.uuid4().hex[:12])[:64]
        response.headers["X-Correlation-Id"] = corr_id
        snap = await asyncio.to_thread(hub.get_snapshot)
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        try:
            activity_summary = await asyncio.to_thread(eng.query_summary, range_kind="day")
        except Exception:
            activity_summary = None
        return {
            "ok": True,
            "correlationId": corr_id,
            "serverTimeMs": int(time.time() * 1000),
            "desktop": snap,
            "water": snap.get("water"),
            "preferences": snap.get("preferences"),
            "activitySummary": activity_summary,
        }

    @router.get("/api/desktop/water", dependencies=[Depends(require_auth)])
    async def get_desktop_water() -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        water = await asyncio.to_thread(hub.get_water)
        return {"ok": True, "water": water}

    @router.post("/api/desktop/water", dependencies=[Depends(require_auth)])
    async def post_desktop_water(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        if not hub.allow_rate("water", limit=60, window_sec=60.0):
            raise HTTPException(status_code=429, detail="Water sync rate limit exceeded.")
        corr_id = (request.headers.get("X-Correlation-Id") or uuid.uuid4().hex[:12])[:64]
        response.headers["X-Correlation-Id"] = corr_id
        raw_ts = body.get("updatedAt")
        water = await asyncio.to_thread(
            hub.update_water,
            intake_ml=body.get("intakeMl"),
            add_ml=body.get("addMl"),
            goal_ml=body.get("goalMl"),
            entries=body.get("entries") if isinstance(body.get("entries"), list) else None,
            date=str(body.get("date") or "") or None,
            client_updated_at=int(raw_ts) if raw_ts is not None else None,
            source=str(body.get("source") or "api"),
        )
        return {
            "ok": True,
            "correlationId": corr_id,
            "staleRejected": bool(water.pop("staleRejected", False)),
            "water": water,
        }

    @router.get("/api/desktop/preferences", dependencies=[Depends(require_auth)])
    async def get_desktop_preferences() -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        prefs = await asyncio.to_thread(hub.get_preferences)
        return {"ok": True, "preferences": prefs}

    @router.post("/api/desktop/preferences", dependencies=[Depends(require_auth)])
    async def post_desktop_preferences(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        if not hub.allow_rate("preferences", limit=60, window_sec=60.0):
            raise HTTPException(status_code=429, detail="Preferences sync rate limit exceeded.")
        corr_id = (request.headers.get("X-Correlation-Id") or uuid.uuid4().hex[:12])[:64]
        response.headers["X-Correlation-Id"] = corr_id
        prefs = await asyncio.to_thread(
            hub.update_preferences,
            body,
            source=str(body.get("source") or "api"),
        )
        return {
            "ok": True,
            "correlationId": corr_id,
            "staleRejected": bool(prefs.pop("staleRejected", False)),
            "preferences": prefs,
        }

    @router.get("/api/desktop/commands/stream", dependencies=[Depends(require_auth)])
    async def stream_desktop_commands() -> StreamingResponse:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        sub_id, queue = hub.subscribe_commands()

        async def _gen() -> AsyncIterator[str]:
            try:
                yield f"event: ready\ndata: {json.dumps({'subId': sub_id})}\n\n"
                while True:
                    try:
                        cmd = await asyncio.wait_for(queue.get(), timeout=20.0)
                        yield f"event: command\ndata: {json.dumps(cmd)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            except asyncio.CancelledError:
                raise
            finally:
                hub.unsubscribe_commands(sub_id)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/api/desktop/commands/{cmd_id}/result", dependencies=[Depends(require_auth)])
    async def post_desktop_command_result(cmd_id: str, body: dict[str, Any]) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        resolved = hub.resolve_command_result(cmd_id, body)
        return {"ok": resolved, "cmdId": cmd_id}

    @router.post("/api/desktop/commands/dispatch", dependencies=[Depends(require_auth)])
    async def dispatch_desktop_command(body: dict[str, Any], request: Request, response: Response) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        if not hub.allow_rate("commands", limit=30, window_sec=60.0):
            raise HTTPException(status_code=429, detail="Desktop command rate limit exceeded.")
        corr_id = (
            str(body.get("correlationId") or "")
            or request.headers.get("X-Correlation-Id")
            or uuid.uuid4().hex[:12]
        )[:64]
        response.headers["X-Correlation-Id"] = corr_id
        return await hub.dispatch_command(
            action=str(body.get("action") or ""),
            params=body.get("params") if isinstance(body.get("params"), dict) else {},
            timeout_sec=float(body.get("timeoutSec", 8.0)),
            correlation_id=corr_id,
        )

    # ── Personal Activity Intelligence (SQLite desktop_activity.db, auth-gated) ──

    @router.post("/api/desktop/activity/ingest", dependencies=[Depends(require_auth)])
    async def ingest_desktop_activity(body: dict[str, Any]) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        res = await asyncio.to_thread(eng.ingest_batch, body)
        # Promote at most one distilled summary (never raw events) into PersonalOS world state
        if ctx.personal_os is not None and res.get("rebuiltDates"):
            try:
                latest_date = res["rebuiltDates"][-1]
                await asyncio.to_thread(eng.promote_daily_summary_to_world_state, ctx.personal_os, latest_date)
            except Exception:
                pass
        return res

    @router.get("/api/desktop/activity/summary", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_summary(
        date: str | None = Query(default=None),
        range_kind: str = Query(default="day", alias="range"),
        tz: str = Query(default="Asia/Jakarta"),
        app: str = Query(default=""),
        category: str = Query(default=""),
    ) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(
            eng.query_summary,
            target_date=date,
            range_kind=range_kind,
            tz_name=tz,
            app_query=app,
            category=category,
        )

    @router.get("/api/desktop/activity/timeline", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_timeline(
        date: str | None = Query(default=None),
        tz: str = Query(default="Asia/Jakarta"),
        q: str = Query(default=""),
        category: str = Query(default=""),
        limit: int = Query(default=100, ge=1, le=300),
    ) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(
            eng.query_timeline,
            target_date=date,
            tz_name=tz,
            q=q,
            category=category,
            limit=limit,
        )

    @router.get("/api/desktop/activity/last-opened", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_last_opened(
        app: str = Query(...),
        tz: str = Query(default="Asia/Jakarta"),
    ) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(eng.find_last_opened, app, tz)

    @router.post("/api/desktop/activity/mappings", dependencies=[Depends(require_auth)])
    async def post_desktop_activity_mapping(body: dict[str, Any]) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(
            eng.upsert_mapping,
            str(body.get("matchKey") or body.get("match_key") or ""),
            str(body.get("displayName") or body.get("display_name") or ""),
            str(body.get("category") or ""),
            bool(body.get("excluded", False)),
        )

    @router.get("/api/desktop/activity/sync-state", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_sync_state() -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return {"ok": True, "devices": await asyncio.to_thread(eng.get_sync_state)}

    @router.get("/api/desktop/activity/export", dependencies=[Depends(require_auth)])
    async def export_desktop_activity() -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(eng.export_all)

    @router.get("/api/desktop/activity/workflows", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_workflows(status: str = Query(default="")) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return {"ok": True, "workflows": await asyncio.to_thread(eng.query_workflows, status)}

    @router.post("/api/desktop/activity/workflows", dependencies=[Depends(require_auth)])
    async def post_desktop_activity_workflow(body: dict[str, Any]) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(
            eng.upsert_workflow,
            str(body.get("workflowId") or body.get("workflow_id") or ""),
            name=str(body.get("name") or "Workflow"),
            status=str(body.get("status") or "confirmed"),
            project_name=str(body.get("projectName") or body.get("project_name") or ""),
            app_ids=body.get("appIds") if isinstance(body.get("appIds"), list) else None,
            app_names=body.get("appNames") if isinstance(body.get("appNames"), list) else None,
            category_hint=str(body.get("categoryHint") or "general"),
        )

    @router.get("/api/desktop/activity/journal", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_journal(
        date: str | None = Query(default=None),
        tz: str = Query(default="Asia/Jakarta"),
    ) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(eng.query_journal, date, tz)

    @router.post("/api/desktop/activity/journal", dependencies=[Depends(require_auth)])
    async def post_desktop_activity_journal(body: dict[str, Any]) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(
            eng.save_journal_note,
            str(body.get("date") or ""),
            str(body.get("note") or ""),
            body.get("projectTags") if isinstance(body.get("projectTags"), list) else None,
        )

    @router.get("/api/desktop/activity/project", dependencies=[Depends(require_auth)])
    async def get_desktop_activity_project(
        name: str = Query(...),
        tz: str = Query(default="Asia/Jakarta"),
    ) -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(eng.query_project_activity, name, tz)

    @router.delete("/api/desktop/activity", dependencies=[Depends(require_auth)])
    async def clear_desktop_activity() -> dict[str, Any]:
        eng = get_desktop_activity_engine(ctx.workspace_dir)
        return await asyncio.to_thread(eng.clear_history)

    return router
