"""Domain APIRouter module: routes_control (Token Usage Analytics, Feature Scheduler & Real Pause/Resume)."""

from __future__ import annotations

import asyncio
import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.context import AppContext
from personal_os_runtime import run_autonomous_personal_os_cycle


class FeatureControlPatchRequest(BaseModel):
    enabled: bool | None = None
    schedule_enabled: bool | None = None
    active_start_wib: str | None = Field(default=None, max_length=10)
    active_end_wib: str | None = Field(default=None, max_length=10)
    days_of_week: list[str] | None = None
    interval_minutes: int | None = Field(default=None, ge=0, le=1440)
    daily_token_cap: int | None = Field(default=None, ge=0, le=100_000_000)
    paused_reason: str | None = Field(default=None, max_length=160)


def _apply_live_side_effects(ctx: AppContext, feature_id: str, enabled: bool) -> None:
    """Propagate Pause/Resume into real running AOI engines immediately."""
    if feature_id == "intel_crawler":
        ctx.intel_engine.toggle_auto_scheduler(enabled)
    elif feature_id == "web_browser":
        os.environ["AOI_BROWSER_ENABLED"] = "1" if enabled else "0"


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth

    @router.get("/api/control/overview", dependencies=[Depends(require_auth)])
    async def get_control_overview(days: int = Query(default=14, ge=1, le=60)) -> dict[str, Any]:
        assert ctx.control_center is not None and ctx.token_ledger is not None
        usage_summary = await asyncio.to_thread(ctx.token_ledger.get_summary, recent_limit=20)
        timeline = await asyncio.to_thread(ctx.token_ledger.get_daily_timeline, days=days)
        today_by_src = await asyncio.to_thread(ctx.token_ledger.get_today_tokens_by_source)
        month_by_src = {
            str(r.get("source") or ""): int(r.get("total_tokens") or 0)
            for r in usage_summary.get("by_source_month") or []
        }
        features = await asyncio.to_thread(
            ctx.control_center.list_features,
            today_tokens_by_source=today_by_src,
            month_tokens_by_source=month_by_src,
        )
        events = await asyncio.to_thread(ctx.control_center.recent_events, limit=30)
        return {
            "ok": True,
            "usage": usage_summary,
            "timeline": timeline,
            "features": features,
            "events": events,
            "intel_scheduler_running": bool(getattr(ctx.intel_engine, "_scheduler_running", False)),
            "browser_enabled": os.getenv("AOI_BROWSER_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"},
        }

    @router.patch("/api/control/features/{feature_id}", dependencies=[Depends(require_auth)])
    async def patch_control_feature(
        feature_id: str, body: FeatureControlPatchRequest
    ) -> dict[str, Any]:
        assert ctx.control_center is not None
        payload = body.model_dump(exclude_unset=True)
        try:
            updated = await asyncio.to_thread(ctx.control_center.update_feature, feature_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if "enabled" in payload:
            _apply_live_side_effects(ctx, feature_id, bool(updated["enabled"]))
        return {"ok": True, "feature": updated}

    @router.post("/api/control/features/{feature_id}/run", dependencies=[Depends(require_auth)])
    async def run_control_feature_now(feature_id: str) -> dict[str, Any]:
        """Trigger a real on-demand cycle for a runnable core feature and record actual telemetry."""
        assert ctx.control_center is not None
        try:
            feat = ctx.control_center.get_feature(feature_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if not feat.get("can_run_now", False):
            raise HTTPException(
                status_code=409,
                detail=f"'{feat.get('human_name', feature_id)}' is a continuous/on-demand service and already live.",
            )
        if not feat.get("enabled", True):
            raise HTTPException(
                status_code=409,
                detail=f"'{feat.get('human_name', feature_id)}' is paused — click Start / Resume first.",
            )
        if feat.get("live_state") == "running":
            raise HTTPException(
                status_code=409,
                detail=f"'{feat.get('human_name', feature_id)}' is already running.",
            )

        start_ts = ctx.control_center.mark_run_started(feature_id)
        try:
            note = "completed"
            if feature_id == "beam_telegram_sync" and ctx.beam_engine is not None:
                sync_res = await asyncio.to_thread(ctx.beam_engine.sync_openclaw_inbound_media)
                purge_res = await asyncio.to_thread(ctx.beam_engine.purge_expired)
                note = f"ingested={sync_res.get('ingested', 0)} purged={purge_res.get('purged_items', 0)}"
            elif feature_id == "kulon_autopilot" and ctx.automation_hub is not None:
                res = await ctx.automation_hub.get_kulon_autopilot_status(probe_live=True)
                probe = res.get("live_probe") or {}
                note = f"reachable={probe.get('reachable', False)} http={probe.get('http_status', '-')}"
            elif feature_id == "web_watchers" and ctx.automation_hub is not None:
                wlist = await asyncio.to_thread(ctx.automation_hub.list_watchers)
                changed = 0
                for w in wlist.get("watchers") or []:
                    if w.get("enabled"):
                        chk = await ctx.automation_hub.check_watcher(w["id"])
                        if chk.get("changed"):
                            changed += 1
                note = f"checked={len(wlist.get('watchers') or [])} changed={changed}"
            elif feature_id == "personal_os_cycle":
                await run_autonomous_personal_os_cycle(
                    ops_engine=ctx.ops_engine,
                    personal_os=ctx.personal_os,
                    proactive_engine=ctx.proactive_engine,
                    learning_engine=ctx.learning_engine,
                    store=ctx.store,
                    compute_mesh=ctx.compute_mesh,
                    intel_engine=ctx.intel_engine,
                    second_brain=ctx.second_brain,
                    vector_engine=ctx.vector_engine,
                    google_workspace=ctx.google_workspace,
                )
                note = "autonomous personal OS cycle completed"
            elif feature_id == "vector_sync":
                await asyncio.to_thread(
                    ctx.vector_engine.sync_all,
                    learning_engine=ctx.learning_engine,
                    second_brain=ctx.second_brain,
                    intel_engine=ctx.intel_engine,
                    store=ctx.store,
                    force=False,
                )
                note = "Qdrant vector sync completed"
            elif feature_id == "intel_crawler":
                res = await ctx.intel_engine.run_tracked_cycle(source="manual_control", force=True)
                if isinstance(res, dict):
                    fetched = res.get("items_fetched", res.get("fetched", res.get("new_items", 0)))
                    stored = res.get("items_stored", res.get("stored", res.get("saved", 0)))
                    status_lbl = res.get("status") or ("ok" if res.get("ok", True) else "done")
                    note = f"intel crawl {status_lbl} (fetched={fetched}, stored={stored})"
                else:
                    note = "intel crawl cycle finished"
            elif feature_id == "learning_dream":
                res = await asyncio.to_thread(
                    ctx.learning_engine.run_dream_consolidation,
                    ops_engine=ctx.ops_engine,
                    second_brain=ctx.second_brain,
                    intel_engine=ctx.intel_engine,
                )
                note = str(res.get("summary") or f"rules={res.get('rules_proposed', 0)} edges={res.get('edges_proposed', 0)}")[:180]
            else:
                note = "triggered"
            ctx.control_center.mark_run_finished(feature_id, start_ts, ok=True, note=note)
            return {"ok": True, "feature": ctx.control_center.get_feature(feature_id), "note": note}
        except Exception as exc:
            ctx.control_center.mark_run_finished(feature_id, start_ts, ok=False, note=str(exc)[:180])
            raise HTTPException(status_code=500, detail=f"Run failed: {exc}") from exc

    @router.post("/api/control/freeze-all", dependencies=[Depends(require_auth)])
    async def freeze_all_background() -> dict[str, Any]:
        assert ctx.control_center is not None
        affected = await asyncio.to_thread(ctx.control_center.freeze_all_background, paused=True)
        for fid in affected:
            _apply_live_side_effects(ctx, fid, False)
        return {"ok": True, "paused": True, "affected": affected}

    @router.post("/api/control/resume-all", dependencies=[Depends(require_auth)])
    async def resume_all_background() -> dict[str, Any]:
        assert ctx.control_center is not None
        affected = await asyncio.to_thread(ctx.control_center.freeze_all_background, paused=False)
        for fid in affected:
            _apply_live_side_effects(ctx, fid, True)
        return {"ok": True, "paused": False, "affected": affected}

    return router
