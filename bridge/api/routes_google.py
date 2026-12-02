"""Domain APIRouter module: routes_google (Multi-Account Google OAuth, Drive Explorer & Indexing)."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from api.context import AppContext
from api.schemas import (
    GoogleAccountSettingsRequest,
    GoogleCalendarEventPatchRequest,
    GoogleCalendarEventWriteRequest,
    GoogleCalendarSelectionRequest,
    GoogleDocCreateRequest,
    GoogleDriveFolderCreateRequest,
    GoogleDriveMoveRequest,
    GoogleDriveRenameRequest,
    GoogleDriveUploadArtifactRequest,
    GoogleDriveUploadFileRequest,
    GoogleIndexSelectionRequest,
    GoogleOAuthStartRequest,
)


def _resolve_request_origin(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}"


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    require_auth = ctx.require_auth
    require_access = ctx.require_access

    @router.get("/api/google/accounts")
    async def get_google_accounts(request: Request) -> dict[str, Any]:
        assert ctx.google_workspace is not None
        origin = _resolve_request_origin(request)
        return await asyncio.to_thread(ctx.google_workspace.list_accounts, request_origin=origin)

    @router.post("/api/google/accounts/{account_key}/refresh-quota", dependencies=[Depends(require_auth)])
    async def post_google_refresh_quota(account_key: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.refresh_storage_quota(account_key)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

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
        origin = _resolve_request_origin(request)
        res = await asyncio.to_thread(
            ctx.google_workspace.start_oauth_flow,
            body.account_key,
            include_write_scope=body.include_write_scope,
            include_calendar_scope=body.include_calendar_scope,
            include_calendar_write_scope=body.include_calendar_write_scope,
            include_classroom_scope=body.include_classroom_scope,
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
        shared_with_me: bool = Query(default=False),
        mime_filter: str | None = Query(default=None),
        page_token: str | None = Query(default=None),
        order_by: str = Query(default="folder,modifiedTime desc"),
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.list_drive_files(
            account_key,
            folder_id=folder_id,
            query=q,
            recent=recent,
            shared_with_me=shared_with_me,
            mime_filter=mime_filter,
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

    @router.patch("/api/google/drive/{account_key}/files/{file_id}/rename", dependencies=[Depends(require_auth)])
    async def patch_google_drive_rename(
        account_key: str,
        file_id: str,
        body: GoogleDriveRenameRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.rename_drive_file(account_key, file_id, body.name)
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.patch("/api/google/drive/{account_key}/files/{file_id}/move", dependencies=[Depends(require_auth)])
    async def patch_google_drive_move(
        account_key: str,
        file_id: str,
        body: GoogleDriveMoveRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.move_drive_file(account_key, file_id, body.target_folder_id)
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.post("/api/google/drive/{account_key}/upload", dependencies=[Depends(require_auth)])
    async def post_google_drive_upload(
        account_key: str,
        body: GoogleDriveUploadFileRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        try:
            raw_bytes = base64.b64decode(body.data_base64, validate=True)
        except Exception:
            return JSONResponse(status_code=422, content={"ok": False, "error": "invalid_base64_payload"})
        if len(raw_bytes) > 25 * 1024 * 1024:
            return JSONResponse(status_code=413, content={"ok": False, "error": "file_exceeds_25mb_upload_limit"})
        res = await ctx.google_workspace.upload_file_to_drive(
            account_key,
            file_name=body.file_name,
            content_bytes=raw_bytes,
            mime_type=body.mime_type or "application/octet-stream",
            folder_id=body.folder_id or "root",
            overwrite=body.overwrite,
        )
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else (409 if res.get("error") == "file_already_exists" else 422))
        return JSONResponse(status_code=code, content=res)

    @router.post("/api/google/drive/{account_key}/upload-artifact", dependencies=[Depends(require_auth)])
    async def post_google_drive_upload_artifact(
        account_key: str,
        body: GoogleDriveUploadArtifactRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        art = ctx.artifact_service.get_artifact(body.artifact_id)
        if not art:
            return JSONResponse(status_code=404, content={"ok": False, "error": "artifact_not_found"})
        fpath = ctx.artifact_service.resolve_artifact_file(body.artifact_id)
        if fpath is None or not fpath.is_file():
            return JSONResponse(status_code=404, content={"ok": False, "error": "artifact_file_missing"})
        raw_bytes = await asyncio.to_thread(fpath.read_bytes)
        res = await ctx.google_workspace.upload_file_to_drive(
            account_key,
            file_name=body.file_name or art.get("filename") or fpath.name,
            content_bytes=raw_bytes,
            mime_type=str(art.get("mime_type") or "application/octet-stream"),
            folder_id=body.folder_id,
            overwrite=body.overwrite,
        )
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else (409 if res.get("error") == "file_already_exists" else 422))
        return JSONResponse(status_code=code, content=res)

    @router.get("/api/google/docs/{account_key}/{document_id}", dependencies=[Depends(require_access)])
    async def get_google_doc(account_key: str, document_id: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.read_google_doc(account_key, document_id)
        return JSONResponse(status_code=200 if res.get("ok") else 422, content=res)

    @router.post("/api/google/docs/{account_key}", dependencies=[Depends(require_auth)])
    async def post_google_doc(account_key: str, body: GoogleDocCreateRequest) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.create_google_doc(
            account_key,
            title=body.title,
            content=body.content,
            folder_id=body.folder_id,
            overwrite=body.overwrite,
        )
        code = 200 if res.get("ok") else (403 if res.get("error") == "write_scope_required" else (409 if res.get("error") == "file_already_exists" else 422))
        return JSONResponse(status_code=code, content=res)

    @router.get("/api/google/gmail/{account_key}/messages", dependencies=[Depends(require_access)])
    async def get_google_gmail_messages(
        account_key: str,
        q: str = Query(default="newer_than:14d", max_length=200),
        limit: int = Query(default=10, ge=1, le=20),
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.search_gmail_messages(account_key, query=q, limit=limit)
        code = 200 if res.get("ok") else (403 if res.get("error") == "gmail_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.get("/api/google/gmail/{account_key}/messages/{message_id}", dependencies=[Depends(require_access)])
    async def get_google_gmail_message_detail(account_key: str, message_id: str) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.read_gmail_message(account_key, message_id=message_id)
        code = 200 if res.get("ok") else (403 if res.get("error") == "gmail_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.post("/api/google/calendar/{account_key}/events", dependencies=[Depends(require_auth)])
    async def post_google_calendar_event(
        account_key: str,
        body: GoogleCalendarEventWriteRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.create_google_calendar_event(
            account_key,
            summary=body.summary,
            start_iso=body.start_iso,
            end_iso=body.end_iso,
            calendar_id=body.calendar_id,
            description=body.description,
            timezone_name=body.timezone,
            all_day=body.all_day,
        )
        code = 200 if res.get("ok") else (403 if res.get("error") == "calendar_write_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.patch("/api/google/calendar/{account_key}/events/{calendar_id}/{event_id}", dependencies=[Depends(require_auth)])
    async def patch_google_calendar_event(
        account_key: str,
        calendar_id: str,
        event_id: str,
        body: GoogleCalendarEventPatchRequest,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.update_google_calendar_event(
            account_key,
            calendar_id,
            event_id,
            summary=body.summary,
            start_iso=body.start_iso,
            end_iso=body.end_iso,
            description=body.description,
            timezone_name=body.timezone,
            all_day=body.all_day,
        )
        code = 200 if res.get("ok") else (403 if res.get("error") == "calendar_write_scope_required" else 422)
        return JSONResponse(status_code=code, content=res)

    @router.delete("/api/google/calendar/{account_key}/events/{calendar_id}/{event_id}", dependencies=[Depends(require_auth)])
    async def delete_google_calendar_event(
        account_key: str,
        calendar_id: str,
        event_id: str,
    ) -> JSONResponse:
        assert ctx.google_workspace is not None
        res = await ctx.google_workspace.delete_google_calendar_event(account_key, calendar_id, event_id)
        code = 200 if res.get("ok") else (403 if res.get("error") == "calendar_write_scope_required" else 422)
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
            excluded=body.excluded,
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
