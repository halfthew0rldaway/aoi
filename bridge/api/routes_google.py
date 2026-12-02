"""Domain APIRouter module: routes_google (Multi-Account Google OAuth, Drive Explorer & Indexing)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from api.context import AppContext
from api.schemas import (
    GoogleAccountSettingsRequest,
    GoogleCalendarSelectionRequest,
    GoogleDriveFolderCreateRequest,
    GoogleIndexSelectionRequest,
    GoogleOAuthStartRequest,
)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth
    require_access = ctx.require_access

    @router.get("/api/google/accounts")
    async def get_google_accounts(request: Request) -> dict[str, Any]:
        assert ctx.google_workspace is not None
        origin = f"{request.url.scheme}://{request.url.netloc}"
        return await asyncio.to_thread(ctx.google_workspace.list_accounts, request_origin=origin)

    @router.post("/api/google/accounts/{account_key}/settings", dependencies=[Depends(require_auth)])
    async def post_google_account_settings(
        account_key: str,
        body: GoogleAccountSettingsRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await asyncio.to_thread(
            ctx.google_workspace.update_account_settings,
            account_key,
            label=body.label,
            indexing_enabled=body.indexing_enabled,
            auto_sync_enabled=body.auto_sync_enabled,
            indexing_paused=body.indexing_paused,
        )
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.post("/api/google/oauth/start", dependencies=[Depends(require_auth)])
    async def post_google_oauth_start(
        body: GoogleOAuthStartRequest,
        request: Request,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        origin = f"{request.url.scheme}://{request.url.netloc}"
        res = await asyncio.to_thread(
            ctx.google_workspace.start_oauth_flow,
            body.account_key,
            include_write_scope=body.include_write_scope,
            request_origin=origin,
        )
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.get("/api/google/oauth/callback")
    async def get_google_oauth_callback(
        code: str | None = Query(default=None),
        state: str | None = Query(default=None),
        error: str | None = Query(default=None),
    ) -> HTMLResponse:
        assert ctx.google_workspace is not None
        if error:
            return HTMLResponse(
                status_code=400,
                content=f"<html><body style='background:#0b0b0f;color:#eee;font-family:sans-serif;padding:24px'><h2>Google Authorization Cancelled</h2><p>Google returned: {error}</p><p>You may close this tab and return to AOI.</p></body></html>",
            )
        if not code or not state:
            return HTMLResponse(
                status_code=400,
                content="<html><body style='background:#0b0b0f;color:#eee;font-family:sans-serif;padding:24px'><h2>Missing OAuth Parameters</h2></body></html>",
            )
        res = await ctx.google_workspace.complete_oauth_callback(code=code, state=state)
        if not res.get("ok"):
            return HTMLResponse(
                status_code=400,
                content=f"<html><body style='background:#0b0b0f;color:#eee;font-family:sans-serif;padding:24px'><h2>Connection Failed</h2><p>{res.get('error')}</p></body></html>",
            )
        return HTMLResponse(
            status_code=200,
            content=(
                "<html><body style='background:#0b0b0f;color:#eee;font-family:sans-serif;padding:24px'>"
                f"<h2>Connected {res.get('account_key')}</h2>"
                f"<p>Signed in as <strong>{res.get('email')}</strong>. You can close this window and refresh Google Drive in AOI.</p>"
                "<script>try{if(window.opener){window.opener.postMessage({type:'aoi-google-connected',account:'"
                + str(res.get("account_key") or "")
                + "'}, window.location.origin);}}catch(e){}</script>"
                "</body></html>"
            ),
        )

    @router.post("/api/google/accounts/{account_key}/disconnect", dependencies=[Depends(require_auth)])
    async def post_google_disconnect(account_key: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.disconnect_account(account_key)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.get("/api/google/calendar/{account_key}/calendars", dependencies=[Depends(require_access)])
    async def get_google_calendars(account_key: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.list_calendars(account_key)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.put("/api/google/calendar/{account_key}/selection", dependencies=[Depends(require_auth)])
    async def put_google_calendar_selection(
        account_key: str,
        body: GoogleCalendarSelectionRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = ctx.google_workspace.set_calendar_selections(account_key, body.calendar_ids)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.post("/api/google/calendar/{account_key}/sync", dependencies=[Depends(require_auth)])
    async def post_google_calendar_sync(account_key: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.sync_selected_calendars(account_key)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.get("/api/google/drive/{account_key}/files", dependencies=[Depends(require_access)])
    async def get_google_drive_files(
        account_key: str,
        folder_id: str = Query(default="root"),
        q: str | None = Query(default=None),
        recent: bool = Query(default=False),
        page_token: str | None = Query(default=None),
        order_by: str = Query(default="folder,modifiedTime desc"),
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.list_drive_files(
            account_key,
            folder_id=folder_id,
            query=q,
            recent=recent,
            page_token=page_token,
            order_by=order_by,
        )
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.get("/api/google/drive/{account_key}/files/{file_id}/preview", dependencies=[Depends(require_access)])
    async def get_google_drive_preview(account_key: str, file_id: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.preview_drive_file(account_key, file_id)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.get("/api/google/drive/{account_key}/files/{file_id}/download", dependencies=[Depends(require_auth)])
    async def get_google_drive_download(account_key: str, file_id: str) -> Response:
        assert ctx.google_workspace is not None
        raw, filename, media_type, err = await ctx.google_workspace.download_drive_file(account_key, file_id)
        if err or raw is None:
            raise HTTPException(status_code=422, detail=err or "download_failed")
        safe_name = filename.replace('"', "").replace("\n", "")[:140]
        return Response(
            content=raw,
            media_type=media_type or "application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{safe_name}"',
                "Cache-Control": "private, no-store",
            },
        )

    @router.post("/api/google/drive/{account_key}/folders", dependencies=[Depends(require_auth)])
    async def post_google_drive_folder(
        account_key: str,
        body: GoogleDriveFolderCreateRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.create_drive_folder(account_key, body.name, parent_id=body.parent_id)
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.get("/api/google/index", dependencies=[Depends(require_access)])
    async def get_google_index(account_key: str | None = Query(default=None)) -> dict[str, Any]:
        assert ctx.google_workspace is not None
        return await asyncio.to_thread(ctx.google_workspace.list_index_selections, account_key)

    @router.post("/api/google/index/selection", dependencies=[Depends(require_auth)])
    async def post_google_index_selection(body: GoogleIndexSelectionRequest) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await asyncio.to_thread(
            ctx.google_workspace.set_index_selection,
            body.account_key,
            target_id=body.target_id,
            target_kind=body.target_kind,
            name=body.name,
            include_subfolders=body.include_subfolders,
            enabled=body.enabled,
        )
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.post("/api/google/index/{account_key}/sync", dependencies=[Depends(require_auth)])
    async def post_google_index_sync(account_key: str, max_files: int = Query(default=15, ge=1, le=50)) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.sync_selected_knowledge(account_key, max_files=max_files)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.delete("/api/google/index/{account_key}/docs/{file_id}", dependencies=[Depends(require_auth)])
    async def delete_google_indexed_doc(account_key: str, file_id: str) -> dict[str, Any]:
        assert ctx.google_workspace is not None
        return await asyncio.to_thread(ctx.google_workspace.remove_indexed_document, account_key, file_id)

    @router.get("/api/google/knowledge/search", dependencies=[Depends(require_access)])
    async def get_google_knowledge_search(
        q: str = Query(..., min_length=2, max_length=200),
        account_key: str | None = Query(default=None),
        limit: int = Query(default=6, ge=1, le=20),
    ) -> dict[str, Any]:
        assert ctx.google_workspace is not None
        return await asyncio.to_thread(
            ctx.google_workspace.search_indexed_knowledge,
            q,
            account_key=account_key,
            limit=limit,
        )

    @router.get("/api/google/college/overview", dependencies=[Depends(require_access)])
    async def get_google_college_overview(
        gmail_q: str = Query(default="newer_than:14d", max_length=160),
        days_ahead: int = Query(default=14, ge=1, le=30),
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.get_college_overview(gmail_query=gmail_q, days_ahead=days_ahead)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    return router
