"""Domain APIRouter module: routes_awareness (Operational Self-Awareness, Manifest, Capabilities & Changelog)."""

from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from api.context import AppContext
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
    async def post_desktop_context(body: dict[str, Any]) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        snap = await asyncio.to_thread(hub.update_context, body)
        return {"ok": True, "desktop": snap}

    @router.get("/api/desktop/context", dependencies=[Depends(require_auth)])
    async def get_desktop_context() -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        snap = await asyncio.to_thread(hub.get_snapshot)
        return {"ok": True, "desktop": snap}

    @router.get("/api/desktop/water", dependencies=[Depends(require_auth)])
    async def get_desktop_water() -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        water = await asyncio.to_thread(hub.get_water)
        return {"ok": True, "water": water}

    @router.post("/api/desktop/water", dependencies=[Depends(require_auth)])
    async def post_desktop_water(body: dict[str, Any]) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        water = await asyncio.to_thread(
            hub.update_water,
            intake_ml=body.get("intakeMl"),
            add_ml=body.get("addMl"),
            goal_ml=body.get("goalMl"),
            entries=body.get("entries") if isinstance(body.get("entries"), list) else None,
        )
        return {"ok": True, "water": water}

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
    async def dispatch_desktop_command(body: dict[str, Any]) -> dict[str, Any]:
        hub = get_desktop_context_hub(ctx.workspace_dir)
        return await hub.dispatch_command(
            action=str(body.get("action") or ""),
            params=body.get("params") if isinstance(body.get("params"), dict) else {},
            timeout_sec=float(body.get("timeoutSec", 8.0)),
            correlation_id=str(body.get("correlationId") or "") or None,
        )

    return router
