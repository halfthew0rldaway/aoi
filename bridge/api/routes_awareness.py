"""Domain APIRouter module: routes_awareness (Operational Self-Awareness, Manifest, Capabilities & Changelog)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Query

from api.context import AppContext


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

    return router
