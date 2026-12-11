"""Domain APIRouter module: routes_hub (Fleet Radar, Web Watchers, Renewal Radar, Kulon 24/7 & Capture)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from api.context import AppContext


class WatcherCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=512)
    selector_keyword: str = Field(default="", max_length=120)
    check_interval_min: int = Field(default=60, ge=15, le=1440)
    notify_telegram: bool = True


class SmartCaptureRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=16384)
    send_to_telegram: bool = False


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth

    @router.get("/api/hub/overview", dependencies=[Depends(require_auth)])
    async def get_hub_overview(probe_kulon: bool = Query(default=False)) -> dict[str, Any]:
        assert ctx.automation_hub is not None and ctx.vault_engine is not None
        fleet, kulon, watchers, vault_list = await asyncio.gather(
            ctx.automation_hub.get_fleet_radar(),
            ctx.automation_hub.get_kulon_autopilot_status(probe_live=probe_kulon),
            asyncio.to_thread(ctx.automation_hub.list_watchers),
            asyncio.to_thread(ctx.vault_engine.list_items),
        )
        renewals = ctx.automation_hub.build_renewal_radar(vault_list["items"])
        return {
            "ok": True,
            "fleet": fleet,
            "kulon": kulon,
            "watchers": watchers,
            "renewals": renewals,
        }

    @router.get("/api/hub/fleet", dependencies=[Depends(require_auth)])
    async def get_hub_fleet() -> dict[str, Any]:
        assert ctx.automation_hub is not None
        return await ctx.automation_hub.get_fleet_radar()

    @router.get("/api/hub/renewals", dependencies=[Depends(require_auth)])
    async def get_hub_renewals() -> dict[str, Any]:
        assert ctx.automation_hub is not None and ctx.vault_engine is not None
        vault_list = await asyncio.to_thread(ctx.vault_engine.list_items)
        return ctx.automation_hub.build_renewal_radar(vault_list["items"])

    @router.get("/api/hub/watchers", dependencies=[Depends(require_auth)])
    async def list_hub_watchers() -> dict[str, Any]:
        assert ctx.automation_hub is not None
        return await asyncio.to_thread(ctx.automation_hub.list_watchers)

    @router.post("/api/hub/watchers", dependencies=[Depends(require_auth)])
    async def create_hub_watcher(body: WatcherCreateRequest) -> dict[str, Any]:
        assert ctx.automation_hub is not None
        try:
            watcher = await asyncio.to_thread(
                ctx.automation_hub.add_watcher,
                label=body.label,
                url=body.url,
                selector_keyword=body.selector_keyword,
                check_interval_min=body.check_interval_min,
                notify_telegram=body.notify_telegram,
            )
            return {"ok": True, "watcher": watcher}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/hub/watchers/{watcher_id}/check", dependencies=[Depends(require_auth)])
    async def check_hub_watcher(watcher_id: str) -> dict[str, Any]:
        assert ctx.automation_hub is not None
        try:
            return await ctx.automation_hub.check_watcher(watcher_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/api/hub/watchers/{watcher_id}", dependencies=[Depends(require_auth)])
    async def delete_hub_watcher(watcher_id: str) -> dict[str, Any]:
        assert ctx.automation_hub is not None
        try:
            return await asyncio.to_thread(ctx.automation_hub.delete_watcher, watcher_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/hub/capture", dependencies=[Depends(require_auth)])
    async def smart_capture(body: SmartCaptureRequest) -> dict[str, Any]:
        assert ctx.automation_hub is not None and ctx.beam_engine is not None
        classification = ctx.automation_hub.classify_capture(body.text)
        item = await asyncio.to_thread(
            ctx.beam_engine.create_snippet,
            title=body.text.splitlines()[0][:64],
            text=body.text,
            direction="aoi_to_telegram" if body.send_to_telegram else "local_drop",
        )
        if body.send_to_telegram:
            await ctx.beam_engine.send_item_to_telegram(item["id"])
        return {"ok": True, "classification": classification, "beam_item": item}

    return router
