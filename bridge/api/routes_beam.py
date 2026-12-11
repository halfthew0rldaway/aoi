"""Domain APIRouter module: routes_beam (Resumable Chunked AirDrop, 2-Way Telegram & Signed Shares)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from api.context import AppContext


class BeamInitUploadRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=256)
    total_size: int = Field(..., ge=0)
    mime_type: str = Field(default="", max_length=120)
    caption: str = Field(default="", max_length=1000)
    ttl_preset: str = Field(default="30d", max_length=16)
    send_to_telegram: bool = True
    chunk_size: int = Field(default=4 * 1024 * 1024, ge=256 * 1024, le=8 * 1024 * 1024)


class BeamSnippetRequest(BaseModel):
    title: str = Field(default="", max_length=160)
    text: str = Field(default="", max_length=65536)
    rich_html: str = Field(default="", max_length=65536)
    content_format: str = Field(default="auto", max_length=24)
    language: str = Field(default="", max_length=32)
    send_to_telegram: bool = True
    ttl_preset: str = Field(default="30d", max_length=16)


class BeamShareRequest(BaseModel):
    hours: int = Field(default=24, ge=1, le=720)
    max_downloads: int = Field(default=0, ge=0, le=1000)


class BeamItemPatchRequest(BaseModel):
    pinned: bool | None = None
    caption: str | None = Field(default=None, max_length=1000)


def _request_origin(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}" if host else ""


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth

    @router.get("/api/beam/status", dependencies=[Depends(require_auth)])
    async def get_beam_status() -> dict[str, Any]:
        assert ctx.beam_engine is not None
        return await asyncio.to_thread(ctx.beam_engine.get_status)

    @router.get("/api/beam/items", dependencies=[Depends(require_auth)])
    async def list_beam_items(
        q: str = Query(default="", max_length=200),
        direction: str = Query(default="", max_length=32),
        kind: str = Query(default="", max_length=16),
        trash: bool = Query(default=False),
    ) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        return await asyncio.to_thread(
            ctx.beam_engine.list_items,
            query=q,
            direction=direction,
            kind=kind,
            include_trash=trash,
        )

    @router.post("/api/beam/uploads/init", dependencies=[Depends(require_auth)])
    async def init_beam_upload(body: BeamInitUploadRequest) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            return await asyncio.to_thread(
                ctx.beam_engine.init_chunked_upload,
                filename=body.filename,
                total_size=body.total_size,
                mime_type=body.mime_type,
                caption=body.caption,
                ttl_preset=body.ttl_preset,
                send_to_telegram=body.send_to_telegram,
                chunk_size=body.chunk_size,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.put("/api/beam/uploads/{upload_id}/chunk", dependencies=[Depends(require_auth)])
    async def put_beam_chunk(
        upload_id: str,
        request: Request,
        index: int = Query(..., ge=0),
    ) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        raw = await request.body()
        if len(raw) > 9 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Chunk exceeds 9 MiB limit")
        try:
            return await asyncio.to_thread(ctx.beam_engine.save_upload_chunk, upload_id, index, raw)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/beam/uploads/{upload_id}/complete", dependencies=[Depends(require_auth)])
    async def complete_beam_upload(upload_id: str, request: Request) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            item, should_tg = await asyncio.to_thread(ctx.beam_engine.complete_chunked_upload, upload_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        tg_result: dict[str, Any] | None = None
        if should_tg:
            tg_result = await ctx.beam_engine.send_item_to_telegram(
                item["id"], request_origin=_request_origin(request)
            )
            refreshed = await asyncio.to_thread(ctx.beam_engine.list_items)
            match = next((x for x in refreshed["items"] if x["id"] == item["id"]), None)
            if match:
                item = match
        return {"ok": True, "item": item, "telegram": tg_result}

    @router.post("/api/beam/upload", dependencies=[Depends(require_auth)])
    async def direct_beam_upload(
        request: Request,
        filename: str = Query(default="upload.bin", min_length=1, max_length=256),
        mime_type: str = Query(default="", max_length=120),
        caption: str = Query(default="", max_length=1000),
        ttl_preset: str = Query(default="30d", max_length=16),
        send_to_telegram: bool = Query(default=True),
    ) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        data = await request.body()
        try:
            item = await asyncio.to_thread(
                ctx.beam_engine.save_direct_file,
                filename=filename,
                content=data,
                mime_type=mime_type,
                caption=caption,
                direction="aoi_to_telegram" if send_to_telegram else "local_drop",
                ttl_preset=ttl_preset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        tg_result = None
        if send_to_telegram:
            tg_result = await ctx.beam_engine.send_item_to_telegram(
                item["id"], request_origin=_request_origin(request)
            )
        return {"ok": True, "item": item, "telegram": tg_result}

    @router.post("/api/beam/snippet", dependencies=[Depends(require_auth)])
    async def create_beam_snippet(body: BeamSnippetRequest, request: Request) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            item = await asyncio.to_thread(
                ctx.beam_engine.create_snippet,
                title=body.title,
                text=body.text,
                rich_html=body.rich_html,
                content_format=body.content_format,
                language=body.language,
                direction="aoi_to_telegram" if body.send_to_telegram else "local_drop",
                ttl_preset=body.ttl_preset,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        tg_result = None
        if body.send_to_telegram:
            tg_result = await ctx.beam_engine.send_item_to_telegram(
                item["id"], request_origin=_request_origin(request)
            )
        return {"ok": True, "item": item, "telegram": tg_result}

    @router.post("/api/beam/items/{item_id}/send-telegram", dependencies=[Depends(require_auth)])
    async def resend_beam_to_telegram(item_id: str, request: Request) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            return await ctx.beam_engine.send_item_to_telegram(
                item_id, request_origin=_request_origin(request)
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/beam/sync-telegram", dependencies=[Depends(require_auth)])
    async def sync_beam_from_telegram() -> dict[str, Any]:
        assert ctx.beam_engine is not None
        return await asyncio.to_thread(ctx.beam_engine.sync_openclaw_inbound_media)

    @router.get("/api/beam/items/{item_id}/download", dependencies=[Depends(require_auth)])
    async def download_beam_item(item_id: str, inline: bool = Query(default=False)) -> FileResponse:
        assert ctx.beam_engine is not None
        try:
            fpath, filename, mime = await asyncio.to_thread(ctx.beam_engine.resolve_download, item_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        safe_inline = inline and mime != "image/svg+xml" and (
            mime.startswith(("image/", "audio/", "video/", "text/")) or mime == "application/pdf"
        )
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
        if safe_inline:
            headers["Content-Disposition"] = f'inline; filename="{filename}"'
            return FileResponse(fpath, media_type=mime, headers=headers)
        return FileResponse(fpath, media_type=mime, filename=filename, headers=headers)

    @router.post("/api/beam/items/{item_id}/share", dependencies=[Depends(require_auth)])
    async def create_beam_share(item_id: str, body: BeamShareRequest, request: Request) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            share = await asyncio.to_thread(
                ctx.beam_engine.create_share_link,
                item_id,
                hours=body.hours,
                max_downloads=body.max_downloads,
            )
            origin = _request_origin(request) or "https://168-110-201-48.sslip.io"
            return {"ok": True, **share, "url": f"{origin}/api/beam/s/{share['token']}"}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/api/beam/shares/{token}", dependencies=[Depends(require_auth)])
    async def revoke_beam_share(token: str) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        return await asyncio.to_thread(ctx.beam_engine.revoke_share_link, token)

    @router.get("/api/beam/s/{token}")
    async def download_beam_shared(token: str) -> FileResponse:
        """Public signed share download endpoint — protected by HMAC token + expiry + max_downloads."""
        assert ctx.beam_engine is not None
        try:
            fpath, filename, mime = await asyncio.to_thread(ctx.beam_engine.resolve_shared_download, token)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=410, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(
            fpath,
            media_type=mime,
            filename=filename,
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
        )

    @router.patch("/api/beam/items/{item_id}", dependencies=[Depends(require_auth)])
    async def patch_beam_item(item_id: str, body: BeamItemPatchRequest) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            item = await asyncio.to_thread(
                ctx.beam_engine.update_item, item_id, pinned=body.pinned, caption=body.caption
            )
            return {"ok": True, "item": item}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/api/beam/items/{item_id}", dependencies=[Depends(require_auth)])
    async def delete_beam_item(item_id: str, permanent: bool = Query(default=False)) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            return await asyncio.to_thread(ctx.beam_engine.delete_item, item_id, permanent=permanent)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/beam/items/{item_id}/restore", dependencies=[Depends(require_auth)])
    async def restore_beam_item(item_id: str) -> dict[str, Any]:
        assert ctx.beam_engine is not None
        try:
            item = await asyncio.to_thread(ctx.beam_engine.restore_item, item_id)
            return {"ok": True, "item": item}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
