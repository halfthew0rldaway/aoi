"""Domain APIRouter module: routes_chat."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import time
import uuid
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

    @router.post("/api/chat/stream", dependencies=[Depends(require_access)])
    async def post_friday_chat_stream(
        body: ChatStreamRequest,
        x_friday_provider_url: str | None = Header(default=None),
        x_friday_provider_key: str | None = Header(default=None),
        x_friday_model: str | None = Header(default=None),
    ) -> StreamingResponse:
        serialized = [m.model_dump(exclude_none=True) for m in body.messages]
        attachments_payload = [a.model_dump() for a in body.attachments]
        # A browser thread is the stable conversation boundary; the provider
        # session remains an independent runtime identifier.
        conversation_id = body.thread_id or body.session_id or uuid.uuid4().hex
        turn_id = uuid.uuid4().hex
        if not any(m["content"].strip() for m in serialized) and not attachments_payload:
            raise HTTPException(status_code=422, detail="Message content or attachment is required")

        async def _event_gen() -> AsyncIterator[str]:
            import sys as _sys

            _fa = _sys.modules.get("friday_api")
            _stream_fn = getattr(_fa, "stream_friday_chat", stream_friday_chat) if _fa is not None else stream_friday_chat
            injected_nodes: list[dict[str, Any]] = []
            async for event_name, payload in _stream_fn(
                store=store,
                messages=serialized,
                include_memory=body.include_memory,
                include_pulse=body.include_pulse,
                include_graph=body.include_graph,
                include_tasks=body.include_tasks,
                voice_mode=body.voice_mode,
                execution_limits=TurnLimits(
                    max_model_calls=body.max_model_calls,
                    max_output_tokens=body.max_output_tokens,
                    max_seconds=body.max_seconds,
                ),
                session_id=body.session_id,
                override_url=x_friday_provider_url,
                override_key=x_friday_provider_key,
                override_model=body.model or x_friday_model,
                attachments=attachments_payload,
                vector_engine=vector_engine,
                resource_coordinator=resource_coordinator,
                web_intel=web_intel,
                openclaw_bridge=ctx.openclaw_bridge,
                artifact_service=_get_artifact_service_factory(),
                conversation_id=conversation_id,
                turn_id=turn_id,
            ):
                if event_name == "meta" and isinstance(payload.get("injected_intel_nodes"), list):
                    injected_nodes = payload["injected_intel_nodes"]
                elif event_name == "done":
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
