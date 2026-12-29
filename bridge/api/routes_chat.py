"""Domain APIRouter module: routes_chat."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import hmac
import os
import re
import time
import uuid
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from api.context import AppContext, sse_event as _sse_event
from api.schemas import *  # noqa: F401,F403
from chat_execution import TurnLimits
from campus_engine import find_campus_activity
from chat_references import reference_offer, sign_reference
from cli_runner import (
    ALLOWED_PROTOCOLS,
    DEFAULT_NODES,
    run_cli_json,
    run_council,
    run_graph_link,
    run_graph_predict,
    run_learn_forget,
    run_node_action,
    run_protocol,
    run_sentinel,
    run_sim,
    run_verify_arbitrage,
    validate_node_action,
)
from friday_chat import get_chat_status, stream_friday_chat
from intel_engine import check_resource_guard
from live_telemetry import _now_wib_iso, _run_cli_path, probe_tailscale_nodes
from voice_engine import VOICE_CATALOG, synthesize_speech_with_meta, transcribe_audio
from web_intelligence import route_research_mode


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter()
    resolved_workspace = ctx.workspace_dir
    resolved_live = ctx.live_mode
    resolved_pd_url = ctx.pocketdock_url
    resolved_pd_key = ctx.pocketdock_key
    resolved_token = ctx.api_token
    store = ctx.store
    telemetry_service = ctx.telemetry_service
    intel_engine = ctx.intel_engine
    second_brain = ctx.second_brain
    ops_engine = ctx.ops_engine
    proactive_engine = ctx.proactive_engine
    learning_engine = ctx.learning_engine
    vector_engine = ctx.vector_engine
    compute_mesh = ctx.compute_mesh
    personal_os = ctx.personal_os
    web_intel = ctx.web_intel
    resource_coordinator = ctx.resource_coordinator
    require_access = ctx.require_access
    require_auth = ctx.require_auth
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _get_artifact_service_factory = ctx.artifact_service_factory
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    def reference_key() -> str:
        return os.getenv("AOI_SESSION_SIGNING_KEY", "").strip() or resolved_token

    def connected_account(account_key: str) -> dict[str, Any] | None:
        if not account_key or ctx.google_workspace is None:
            return None
        return next((account for account in ctx.google_workspace.list_accounts()["accounts"]
                     if account["account_key"] == account_key and account["connected"] and account["google_sub"]), None)

    @router.post("/api/chat/references/resolve", dependencies=[Depends(require_private_artifact_auth)])
    async def resolve_chat_reference(body: ChatReferenceRequest) -> dict[str, Any]:
        ref = body.model_dump()
        key = reference_key()
        account = await asyncio.to_thread(connected_account, body.account_key)
        subject = str(account["google_sub"]) if account else ""
        expected = sign_reference(key, body.conversation_id, ref, subject) if key else ""
        if not key or not hmac.compare_digest(body.signature, expected):
            raise HTTPException(status_code=404, detail="This reference is unavailable or the Google account needs reconnecting.")

        fid = body.source_id
        record: dict[str, Any] | None = None
        try:
            if account and ctx.google_workspace is not None:
                if body.kind in {"drive_file", "google_doc", "drive_folder"}:
                    record = await ctx.google_workspace.resolve_drive_item(body.account_key, fid, with_path=body.kind == "drive_folder")
                elif body.kind == "gmail_message":
                    record = await ctx.google_workspace.read_gmail_message(body.account_key, message_id=fid)
                    if record.get("ok"):
                        email = urllib.parse.quote(str(account.get("email") or ""), safe="")
                        record["url"] = f"https://mail.google.com/mail/u/{email}/#all/{urllib.parse.quote(fid, safe='')}"
                elif body.kind == "google_calendar_event":
                    record = await ctx.google_workspace.resolve_calendar_event(body.account_key, body.calendar_id, fid)
            elif body.kind == "artifact":
                artifact = await asyncio.to_thread(_get_artifact_service().get_artifact, fid)
                record = {"ok": True, "artifact": artifact} if artifact else None
            elif body.kind == "note" and fid.isdecimal():
                note = await asyncio.to_thread(second_brain.get_note, int(fid))
                record = {"ok": True, "title": note["title"], "body": note["content"][:12000]} if note else None
            elif body.kind == "knowledge" and fid.isdecimal():
                node = await asyncio.to_thread(intel_engine.get_node, int(fid))
                record = {"ok": True, "title": node.get("title"), "body": node.get("summary")} if node else None
            elif body.kind == "saved_content":
                item = await asyncio.to_thread(personal_os.get_inbox_item, fid)
                if item and item.get("status") != "discarded":
                    raw_url = str(item.get("source_url") or item.get("url") or "").strip()
                    safe_url = raw_url if urllib.parse.urlsplit(raw_url).scheme in {"http", "https"} else None
                    record = {
                        "ok": True,
                        "title": item.get("title") or "Saved content",
                        "body": str(item["raw_content"])[:12000],
                        "url": safe_url,
                    }
            elif body.kind == "research":
                session = await asyncio.to_thread(web_intel.get_research_session, fid)
                record = {"ok": True, "title": session.get("topic"), "body": session.get("summary") or session.get("status")} if session else None
            elif body.kind == "dossier":
                dossier = await asyncio.to_thread(personal_os.get_research_dossier, fid)
                record = {"ok": True, "title": dossier.get("topic"), "body": dossier.get("summary")} if dossier else None
            elif body.kind == "calendar_event":
                events = await asyncio.to_thread(proactive_engine.list_calendar_events)
                event = next((item for item in events if str(item.get("id")) == fid), None)
                record = {"ok": True, "title": event.get("title"), "body": event.get("notes"),
                          "start_iso": event.get("start_iso"), "end_iso": event.get("end_iso")} if event else None
            elif body.kind == "kulon_activity":
                record = await asyncio.to_thread(lambda: find_campus_activity(store.get_campus(), fid))
        except httpx.HTTPError:
            raise HTTPException(status_code=503, detail="Google is temporarily unavailable. Try this reference again.") from None
        if not record or not record.get("ok"):
            raise HTTPException(status_code=404, detail="This reference is unavailable. Check the source permissions or reconnect the account.")
        return {**record, "account_label": account["label"] if account else None}

    @router.get("/api/chat/status")
    async def get_friday_chat_status(
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> dict[str, Any]:
        return await get_chat_status(
            store=store,
            override_url=x_friday_provider_url,
            override_key=x_friday_provider_key,
            override_model=x_friday_model,
        )

    @router.post("/api/chat/stream", dependencies=[Depends(require_auth)])
    async def post_friday_chat_stream(
        body: ChatStreamRequest,
        request: Request,
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> StreamingResponse:
        if body.selected_context:
            await require_private_artifact_auth(
                request, request.headers.get("authorization"), request.headers.get("x-aoi-ingress"),
            )
        serialized = [m.model_dump(exclude_none=True) for m in body.messages]
        attachments_payload = [a.model_dump() for a in body.attachments]
        # A browser thread is the stable conversation boundary; the provider
        # session remains an independent runtime identifier.
        conversation_id = body.thread_id or body.session_id or uuid.uuid4().hex
        turn_id = uuid.uuid4().hex
        if not any(m["content"].strip() for m in serialized) and not attachments_payload:
            raise HTTPException(status_code=422, detail="Message content or attachment is required")

        # Hydrate authoritative persisted thread history & timestamps so thin clients
        # (e.g. Desktop Voice sending only the latest turn) retain full conversational memory
        # and clients cannot drop or override canonical timestamps.
        try:
            persisted_thread = await asyncio.to_thread(ops_engine.get_chat_thread, conversation_id)
            if persisted_thread and isinstance(persisted_thread.get("messages"), list):
                persisted_msgs = [pm for pm in persisted_thread["messages"] if isinstance(pm, dict)]
                if len(serialized) == 1 and serialized[0].get("role") == "user" and persisted_msgs:
                    latest_content = str(serialized[0].get("content") or "").strip()
                    tail_pm = persisted_msgs[-1]
                    is_dup_tail = (
                        tail_pm.get("role") == "user"
                        and str(tail_pm.get("content") or "").strip() == latest_content
                    )
                    prior_pool = persisted_msgs[:-1] if is_dup_tail else persisted_msgs
                    hydrated_prior: list[dict[str, Any]] = []
                    for pm in prior_pool[-14:]:
                        role = str(pm.get("role") or "").strip()
                        content = str(pm.get("content") or "").strip()
                        if role in ("user", "assistant") and content:
                            entry: dict[str, Any] = {"role": role, "content": content}
                            for tk in ("id", "created_at_ms", "createdAt", "created_at", "updated_at_ms", "updated_at", "recorded_at_ms", "timezone"):
                                if pm.get(tk) is not None:
                                    entry[tk] = pm[tk]
                            hydrated_prior.append(entry)
                    if hydrated_prior:
                        serialized = [*hydrated_prior, serialized[0]]
                by_id = {str(pm.get("id")): pm for pm in persisted_msgs if pm.get("id")}
                for idx, sm in enumerate(serialized):
                    pm = by_id.get(str(sm.get("id") or ""))
                    if pm is None and idx < len(persisted_msgs):
                        cand = persisted_msgs[idx]
                        if cand.get("role") == sm.get("role") and str(cand.get("content") or "").strip() == str(sm.get("content") or "").strip():
                            pm = cand
                    if pm:
                        for tk in ("created_at_ms", "createdAt", "created_at", "updated_at_ms", "updated_at", "recorded_at_ms", "timezone"):
                            if pm.get(tk) is not None:
                                sm[tk] = pm[tk]
        except Exception:
            pass

        req_mode = str(body.response_mode or "auto").strip().lower()
        eff_calls = body.max_model_calls
        eff_tokens = body.max_output_tokens
        eff_secs = body.max_seconds
        if req_mode == "thinking":
            eff_calls = max(eff_calls, 7)
            eff_tokens = max(eff_tokens, 10240)
            eff_secs = max(eff_secs, 220)
        elif req_mode == "simple":
            eff_calls = min(eff_calls, 3)
            eff_tokens = min(eff_tokens, 1600)
        execution_limits = TurnLimits(
            max_model_calls=eff_calls,
            max_output_tokens=eff_tokens,
            max_seconds=eff_secs,
        )

        async def _event_gen() -> AsyncIterator[str]:
            import sys as _sys

            _fa = _sys.modules.get("friday_api")
            _stream_fn = getattr(_fa, "stream_friday_chat", stream_friday_chat) if _fa is not None else stream_friday_chat
            injected_nodes: list[dict[str, Any]] = []
            selection = body.selected_context
            selected_evidence = None
            selected_offer = None
            if selection:
                selected_evidence = {"kind": selection.kind, "availability": "source unavailable"}
                fid = selection.source_id
                try:
                    async with asyncio.timeout(15):
                        if selection.kind == "drive_file" and ctx.google_workspace is not None and re.fullmatch(r"[A-Za-z0-9_-]+", fid):
                            account_before = await asyncio.to_thread(connected_account, selection.account_key)
                            if account_before:
                                source = await ctx.google_workspace.preview_drive_file(selection.account_key, fid, max_chars=6000)
                                account_after = await asyncio.to_thread(connected_account, selection.account_key)
                                if source.get("ok") and account_after and account_before["google_sub"] == account_after["google_sub"]:
                                    selected_evidence.update(availability="resolved", title=source.get("name"), body=source.get("preview"),
                                                             observed_modified_time=source.get("modified_time"), truncated=source.get("truncated"))
                        elif selection.kind == "note" and fid.isascii() and fid.isdecimal() and len(fid) <= 18:
                            note = await asyncio.to_thread(second_brain.get_note, int(fid))
                            if note:
                                selected_evidence.update(availability="resolved", title=note["title"], body=note["content"][:6000])
                        elif selection.kind == "knowledge" and fid.isascii() and fid.isdecimal() and len(fid) <= 18:
                            node = await asyncio.to_thread(intel_engine.get_node, int(fid))
                            if node:
                                selected_evidence.update(
                                    availability="resolved", title=node.get("title"), body=str(node.get("summary") or "")[:6000],
                                    status=node.get("status"), last_updated=node.get("last_updated"),
                                    ttl_expires_at=node.get("ttl_expires_at"),
                                )
                        elif selection.kind == "kulon_activity":
                            activity = await asyncio.to_thread(lambda: find_campus_activity(store.get_campus(), fid))
                            if activity:
                                selected_evidence.update(activity, availability="resolved")
                except (TimeoutError, httpx.HTTPError):
                    selected_evidence["availability"] = "temporarily unavailable"
                if selected_evidence["availability"] == "resolved":
                    offer = reference_offer(selection.kind, fid, selected_evidence.get("title"), selection.account_key)
                    key = reference_key()
                    account = await asyncio.to_thread(connected_account, selection.account_key) if selection.account_key else None
                    if offer and key and (not selection.account_key or account):
                        selected_evidence["reference"] = offer
                        selected_offer = {**offer, "conversation_id": conversation_id, "turn_id": turn_id,
                                          "signature": sign_reference(key, conversation_id, offer, str(account["google_sub"]) if account else "")}
            try:
                async for event_name, payload in _stream_fn(
                    store=store,
                    messages=serialized,
                    include_memory=body.include_memory,
                    include_pulse=body.include_pulse,
                    include_graph=body.include_graph,
                    include_tasks=body.include_tasks,
                    voice_mode=body.voice_mode,
                    response_mode=req_mode,
                    execution_limits=execution_limits,
                    session_id=body.session_id,
                    override_url=x_friday_provider_url,
                    override_key=x_friday_provider_key,
                    override_model=body.model or x_friday_model,
                    attachments=attachments_payload,
                    vector_engine=vector_engine,
                    resource_coordinator=resource_coordinator,
                    web_intel=web_intel,
                    openclaw_bridge=ctx.openclaw_bridge,
                    vault_engine=ctx.vault_engine,
                    beam_engine=ctx.beam_engine,
                    control_center=ctx.control_center,
                    token_ledger=ctx.token_ledger,
                    automation_hub=ctx.automation_hub,
                    intel_engine=ctx.intel_engine,
                    system_awareness=ctx.system_awareness,
                    **(
                        {"reminder_service": ctx.reminder_service}
                        if "reminder_service" in getattr(getattr(_stream_fn, "__code__", None), "co_varnames", ())
                        else {}
                    ),
                    artifact_service=_get_artifact_service_factory(),
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    **({"client_surface": body.client_surface} if body.client_surface not in {"web", "aoi_web"} else {}),
                    **({"device_id": body.device_id} if body.device_id else {}),
                    **({"selected_evidence": selected_evidence} if selection else {}),
                ):
                    if event_name == "reference":
                        key = reference_key()
                        account_key = str(payload.get("account_key") or "")
                        account = await asyncio.to_thread(connected_account, account_key) if account_key else None
                        if not key or (account_key and not account):
                            continue
                        payload = {**payload, "conversation_id": conversation_id, "signature": sign_reference(
                            key, conversation_id, payload, str(account["google_sub"]) if account else "",
                        )}
                    if event_name == "meta" and isinstance(payload.get("injected_intel_nodes"), list):
                        injected_nodes = payload["injected_intel_nodes"]
                    elif event_name == "done":
                        if body.persist_to_thread and payload.get("full_text"):
                            try:
                                last_user_msg_obj = next(
                                    (m for m in reversed(serialized) if m.get("role") == "user"),
                                    {},
                                )
                                last_user_text = str(last_user_msg_obj.get("content") or "")
                                persisted = await asyncio.to_thread(
                                    ops_engine.append_chat_turn,
                                    conversation_id,
                                    user_content=last_user_text,
                                    assistant_content=str(payload.get("full_text") or ""),
                                    source_interface=body.client_surface,
                                    device_id=body.device_id,
                                    turn_id=turn_id,
                                    timezone_name=str(last_user_msg_obj.get("timezone") or "Asia/Jakarta"),
                                    recorded_at_ms=last_user_msg_obj.get("recorded_at_ms"),
                                )
                                payload["thread_id"] = persisted["id"]
                            except Exception:
                                pass
                        if injected_nodes and payload.get("full_text"):
                            try:
                                from friday_chat import record_answer_knowledge_telemetry

                                await asyncio.to_thread(
                                    record_answer_knowledge_telemetry,
                                    resolved_workspace,
                                    injected_nodes,
                                    str(payload.get("full_text") or ""),
                                )
                            except Exception:
                                pass
                        if ctx.token_ledger is not None:
                            try:
                                raw_u = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
                                tools_inv = payload.get("tools_invoked")
                                t_calls = len(tools_inv) if isinstance(tools_inv, list) else raw_u.get("tool_calls")
                                recorded = await asyncio.to_thread(
                                    ctx.token_ledger.record_event,
                                    source="friday_regenerate" if body.is_regenerate else "friday_chat",
                                    raw_usage=raw_u,
                                    thread_id=body.thread_id or body.session_id or conversation_id,
                                    turn_id=turn_id,
                                    provider=str(payload.get("engine") or "") or None,
                                    model=str(payload.get("model") or "") or None,
                                    tool_calls=t_calls,
                                    tool_rounds=raw_u.get("tool_rounds"),
                                    latency_ms=payload.get("latency_ms"),
                                )
                                merged_u = dict(raw_u)
                                for k in (
                                    "prompt_tokens",
                                    "cached_tokens",
                                    "uncached_prompt_tokens",
                                    "completion_tokens",
                                    "reasoning_tokens",
                                    "total_tokens",
                                    "tool_calls",
                                    "tool_rounds",
                                    "usage_source",
                                    "cost_usd",
                                    "cost_status",
                                    "provider",
                                    "model",
                                    "latency_ms",
                                ):
                                    if recorded.get(k) is not None or k not in merged_u:
                                        merged_u[k] = recorded.get(k)
                                payload["usage"] = merged_u
                            except Exception:
                                pass
                    payload.setdefault("turn_id", turn_id)
                    yield _sse_event(event_name, payload)
                    if event_name == "meta" and selected_offer:
                        yield _sse_event("reference", selected_offer)
                        selected_offer = None
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                err_msg = f"Friday hit an unexpected stream error: {type(exc).__name__}: {exc}"
                yield _sse_event("delta", {"text": err_msg, "turn_id": turn_id})
                yield _sse_event("done", {"full_text": err_msg, "error": True, "turn_id": turn_id})

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/api/chat/usage")
    async def get_chat_usage(
        thread_id: str | None = Query(default=None),
        limit: int = Query(default=12, ge=1, le=50),
    ) -> dict[str, Any]:
        assert ctx.token_ledger is not None
        return await asyncio.to_thread(ctx.token_ledger.get_summary, thread_id=thread_id, recent_limit=limit)

    @router.get("/api/chat/threads")
    async def get_chat_threads(limit: int | None = Query(default=None, ge=1)) -> dict[str, Any]:
        return {"ok": True, "threads": ops_engine.list_chat_threads(limit=limit)}

    @router.get("/api/chat/threads/stream", dependencies=[Depends(require_auth)])
    async def stream_chat_thread_events(
        request: Request,
        since_seq: int | None = Query(default=None, ge=0),
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
        heartbeat_sec: float = Query(default=25.0, ge=1.0, le=120.0),
        max_events: int | None = Query(default=None, ge=1, le=200),
    ) -> StreamingResponse:
        """Real-time cross-surface chat thread synchronization stream (SSE)."""
        header_seq = (
            int(str(last_event_id).strip())
            if (last_event_id and str(last_event_id).strip().isdigit())
            else None
        )
        if header_seq is not None and (since_seq is None or since_seq == 0):
            cursor = header_seq
        elif since_seq is not None:
            cursor = int(since_seq)
        else:
            cursor = ops_engine.get_latest_chat_event_seq()

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=128)

        def _on_ev(ev: dict[str, Any]) -> None:
            def _push() -> None:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(ev)
                except asyncio.QueueFull:
                    pass

            try:
                loop.call_soon_threadsafe(_push)
            except RuntimeError:
                pass

        def _fmt(event_name: str, data: dict[str, Any], seq: int | None = None) -> str:
            lines: list[str] = []
            if seq is not None and seq > 0:
                lines.append(f"id: {seq}")
            lines.append(f"event: {event_name}")
            lines.append(f"data: {json.dumps(data, ensure_ascii=False, default=str)}")
            return "\n".join(lines) + "\n\n"

        async def _gen() -> AsyncIterator[str]:
            sent = 0
            last_seq = cursor
            unsub = ops_engine.subscribe_chat_events(_on_ev)
            try:
                missed = ops_engine.list_chat_events_since(since_seq=cursor, limit=100)
                yield _fmt(
                    "sync_ready",
                    {
                        "ok": True,
                        "since_seq": cursor,
                        "replayed_count": len(missed),
                        "latest_seq": ops_engine.get_latest_chat_event_seq(),
                    },
                )
                for ev in missed:
                    seq = int(ev.get("seq") or 0)
                    if seq <= last_seq:
                        continue
                    last_seq = seq
                    yield _fmt(str(ev.get("event_type") or "thread_updated"), ev, seq=seq)
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=heartbeat_sec)
                    except asyncio.TimeoutError:
                        yield _fmt("heartbeat", {"latest_seq": ops_engine.get_latest_chat_event_seq()})
                        continue
                    seq = int(ev.get("seq") or 0)
                    if seq and seq <= last_seq:
                        continue
                    if seq:
                        last_seq = seq
                    yield _fmt(str(ev.get("event_type") or "thread_updated"), ev, seq=seq or None)
                    sent += 1
                    if max_events is not None and sent >= max_events:
                        return
            finally:
                unsub()

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/api/chat/threads/{thread_id}")
    async def get_chat_thread_by_id(thread_id: str) -> dict[str, Any]:
        thread = ops_engine.get_chat_thread(thread_id)
        if not thread:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {"ok": True, "thread": thread}

    @router.put("/api/chat/threads/{thread_id}", dependencies=[Depends(require_auth)])
    async def put_chat_thread(thread_id: str, body: ChatThreadUpsertRequest) -> dict[str, Any]:
        try:
            saved = ops_engine.upsert_chat_thread(
                {
                    "id": thread_id,
                    "title": body.title,
                    "updatedAt": body.updatedAt,
                    "messages": body.messages,
                }
            )
            return {"ok": True, "thread": saved}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/chat/threads/sync", dependencies=[Depends(require_access)])
    async def post_chat_threads_sync(body: ChatThreadsSyncRequest) -> dict[str, Any]:
        merged = ops_engine.sync_chat_threads([t.model_dump() for t in body.threads])
        return {"ok": True, "threads": merged}

    @router.delete("/api/chat/threads/{thread_id}", dependencies=[Depends(require_auth)])
    async def delete_chat_thread_route(thread_id: str) -> dict[str, Any]:
        removed = ops_engine.delete_chat_thread(thread_id)
        return {"ok": True, "removed": removed}

    return router
