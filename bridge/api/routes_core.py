"""Domain APIRouter module: routes_core."""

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
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from api.context import AppContext, sse_event as _sse_event
from api.session import sessions_enabled
from api.schemas import *  # noqa: F401,F403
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
from pocketdock_repository import PocketDockRepository
from runtime_resources import ResourceAdmissionDenied
from deepgram_voice import (
    DEEPGRAM_LISTEN_WS_URL,
    DeepgramNova3TranscriptAccumulator,
    build_deepgram_keyterms,
    build_deepgram_listen_params,
    get_deepgram_api_key,
    get_deepgram_project_id,
    get_voice_provider_status,
    is_deepgram_voice_active,
    set_runtime_voice_provider,
)
from voice_engine import (
    PLAYBACK_COORDINATOR,
    VOICE_CATALOG,
    VOICE_RESOURCE_MANAGER,
    VOICE_USAGE_LEDGER,
    VoiceTtsUnavailableError,
    cancel_active_tts,
    get_active_voice_catalog,
    get_canonical_voice_config,
    get_voice_diagnostics,
    stream_active_tts_pcm,
    stream_gemini_tts_pcm,
    synthesize_speech_with_meta,
    transcribe_audio,
    warm_static_phrase_cache,
)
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
    pocketdock_repository = PocketDockRepository(
        base_url=resolved_pd_url,
        api_key=resolved_pd_key,
        store=store,
        ops_engine=ops_engine,
        live_mode=resolved_live,
    )
    proactive_engine = ctx.proactive_engine
    learning_engine = ctx.learning_engine
    vector_engine = ctx.vector_engine
    compute_mesh = ctx.compute_mesh
    personal_os = ctx.personal_os
    web_intel = ctx.web_intel
    resource_coordinator = ctx.resource_coordinator
    require_auth = ctx.require_auth
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/health")
    async def get_health() -> dict[str, Any]:
        return {
            "ok": True,
            "mode": "live" if resolved_live else "snapshot",
            "workspace": str(resolved_workspace),
            "db_ok": store.check_db_ok(),
            "pocketdock_reachable": await _check_pocketdock_reachable(),
            "auth_required": bool(resolved_token),
        }

    @router.get("/api/auth/session")
    async def get_auth_session(
        request: Request,
        authorization: str | None = Header(default=None),
        ingress_assertion: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> dict[str, Any]:
        """Report how this request is authenticated, without challenging it.

        The panel uses this to distinguish "I am the owner, everything is seamless" from
        "nobody is recognized" so it can prompt once instead of failing every surface.
        It is deliberately unauthenticated: revealing nothing about the owner beyond a
        boolean is what keeps it safe to call on first paint.
        """
        level = ctx.request_principal(request, authorization, ingress_assertion)
        if level == "owner_ingress":
            ctx._attach_session_cookie(request)
        return {
            "authenticated": level in ("operator", "owner", "owner_ingress"),
            "level": level,
            "owner": ctx.trusted_login_for(request),
            "sessions_supported": sessions_enabled(),
            "requires_prompt": level in ("none", "discovery"),
        }

    @router.get("/api/resources/admission", dependencies=[Depends(require_auth)])
    async def get_resource_admission_stats() -> dict[str, Any]:
        return {"ok": True, **resource_coordinator.get_stats()}

    @router.get("/api/pulse")
    async def get_pulse(
        request: Request, authorization: str | None = Header(default=None),
        ingress: str | None = Header(default=None, alias="X-AOI-Ingress"),
    ) -> dict[str, Any]:
        try:
            await require_auth(request, authorization, ingress)
            campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
        except HTTPException as exc:
            if exc.status_code != 401:
                raise
            campus = None
        return {
            "mood": store.get_mood(),
            "protocol": store.get_protocol(),
            "profile": store.get_profile(),
            "campus": campus,
            "gaming": store.get_gaming() or telemetry_service.radar_cache.get("gaming"),
            "github": store.get_github() or telemetry_service.radar_cache.get("github"),
            "journey": store.get_journey(),
        }

    @router.get("/api/telemetry/live")
    async def get_live_telemetry(force: bool = Query(default=False)) -> dict[str, Any]:
        return await telemetry_service.get_live_snapshot(DEFAULT_NODES, force=force)

    @router.get("/api/radar/status")
    async def get_radar_status() -> dict[str, Any]:
        return telemetry_service.radar_cache

    @router.post("/api/radar/sync", dependencies=[Depends(require_auth)])
    async def post_radar_sync() -> dict[str, Any]:
        return await telemetry_service.sync_radar(force=True)

    @router.post("/api/doctor/heal", dependencies=[Depends(require_auth)])
    async def post_doctor_heal() -> dict[str, Any]:
        return await telemetry_service.heal_doctor()

    @router.post("/api/protocol", dependencies=[Depends(require_auth)])
    async def post_protocol(body: ProtocolRequest) -> dict[str, Any]:
        if body.mode not in ALLOWED_PROTOCOLS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid protocol mode '{body.mode}'. Allowed: {sorted(ALLOWED_PROTOCOLS)}",
            )
        if not resolved_live:
            proto = store.set_protocol_overlay(body.mode, hours=body.hours)
            return {"ok": True, "protocol": proto}

        rc, stdout, stderr = await run_protocol(body.mode, hours=body.hours)
        if rc != 0:
            detail = stderr or stdout or f"friday-protocol failed with exit code {rc}"
            raise HTTPException(status_code=502, detail=detail)

        cli_proto: dict[str, Any] | None = None
        if stdout:
            try:
                parsed = json.loads(stdout)
                if isinstance(parsed, dict) and parsed.get("mode"):
                    cli_proto = parsed
            except json.JSONDecodeError:
                pass
        if cli_proto is None:
            queried = await run_cli_json(["friday-protocol", "--json"])
            if isinstance(queried, dict) and queried.get("mode"):
                cli_proto = queried

        proto = cli_proto if cli_proto is not None else store.get_protocol()
        return {"ok": True, "protocol": proto}

    @router.get("/api/nodes")
    async def get_nodes() -> dict[str, Any]:
        nodes = await probe_tailscale_nodes(DEFAULT_NODES)
        sentinel: dict[str, Any] = {
            "ssh_failed_count": 0,
            "listening_ports": [18789, 18880, 18890],
            "alerts": [],
            "source": "tailscale" if any(n.get("last_seen") for n in nodes) else "snapshot",
        }
        if resolved_live:
            live_sentinel = await run_sentinel()
            if isinstance(live_sentinel, dict):
                if isinstance(live_sentinel.get("nodes"), list):
                    nodes = live_sentinel["nodes"]
                sentinel = {
                    "ssh_failed_count": int(live_sentinel.get("ssh_failed_count", 0)),
                    "listening_ports": list(live_sentinel.get("listening_ports", [])),
                    "alerts": list(live_sentinel.get("alerts", [])),
                    "source": "live",
                }
        return {"nodes": nodes, "sentinel": sentinel}

    @router.post("/api/nodes/{name}/action", dependencies=[Depends(require_auth)])
    async def post_node_action(name: str, body: NodeActionRequest) -> dict[str, Any]:
        try:
            validate_node_action(name, body.action, body.target)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if not resolved_live:
            return {
                "ok": True,
                "node": name,
                "action": body.action,
                "output": {
                    "preview": True,
                    "target": body.target,
                    "status": f"Simulated {body.action} on {name} (snapshot mode)",
                },
            }

        output = await run_node_action(name, body.action, body.target)
        ok = True
        if isinstance(output, dict) and "returncode" in output:
            ok = output["returncode"] == 0
        return {"ok": ok, "node": name, "action": body.action, "output": output}

    @router.get("/api/memory/graph")
    async def get_memory_graph(
        q: str = Query(default=""),
        limit: int | None = Query(default=None, ge=1, le=100),
        rules_after_id: int | None = Query(default=None, ge=0),
        edges_after_id: int | None = Query(default=None, ge=0),
        intel_after_id: int | None = Query(default=None, ge=0),
        notes_after_id: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        if limit is None:
            # Keep the original complete response for existing API consumers.
            payload = store.get_memory_graph(q=q)
            payload["intel_nodes"] = intel_engine.list_nodes(query=q, limit=None) if intel_engine.db_path.is_file() else []
            payload["notes"] = second_brain.list_notes(query=q, limit=None) if second_brain.db_path.is_file() else []
            return payload

        payload = store.get_memory_graph_page(
            q=q,
            limit=limit,
            rules_after_id=rules_after_id,
            edges_after_id=edges_after_id,
        )

        intel_page = (
            intel_engine.browse_nodes(
                query=q.strip() or None,
                limit=limit,
                after_id=intel_after_id,
            )
            if intel_engine.db_path.is_file()
            else {"items": [], "limit": limit, "total": 0, "has_more": False, "next_cursor": None}
        )
        notes_page = (
            second_brain.list_notes_page(
                after_id=notes_after_id,
                limit=limit,
                query=q,
                include_content=False,
            )
            if second_brain.db_path.is_file()
            else {"items": [], "limit": limit, "total": 0, "has_more": False, "next_cursor": None}
        )
        payload["intel_nodes"] = [
            {
                **node,
                "key_facts": [],
                "metrics": {},
                "sources": [],
                "related_entities": [],
            }
            for node in intel_page["items"]
        ]
        payload["notes"] = notes_page["items"]
        payload["intel_nodes_page"] = {
            "total": intel_page["total"],
            "limit": intel_page["limit"],
            "has_more": intel_page["has_more"],
            "next_cursor": intel_page["next_cursor"],
        }
        payload["notes_page"] = {
            "total": notes_page["total"],
            "limit": notes_page["limit"],
            "has_more": notes_page["has_more"],
            "next_cursor": notes_page["next_cursor"],
        }
        return payload

    @router.get("/api/brain/notes")
    async def get_brain_notes(q: str = Query(default="")) -> dict[str, Any]:
        if q.strip():
            return {"ok": True, "notes": second_brain.list_notes(query=q, limit=None), "folders": second_brain.list_folders()}
        return second_brain.get_status()

    @router.get("/api/brain/notes/{note_id}")
    async def get_brain_note(note_id: int) -> dict[str, Any]:
        note = second_brain.get_note(note_id)
        if note is None:
            raise HTTPException(status_code=404, detail="Brain note not found")
        return {"ok": True, "note": note}

    @router.post("/api/brain/sync", dependencies=[Depends(require_auth)])
    async def post_brain_sync():
        try:
            res = second_brain.sync_folders()
        except ResourceAdmissionDenied as exc:
            return JSONResponse(status_code=503, content={"ok": False, "detail": exc.as_dict()})
        return {"ok": True, **res, **second_brain.get_status()}

    @router.post("/api/brain/folders", dependencies=[Depends(require_auth)])
    async def post_brain_folder(body: BrainFolderRequest):
        try:
            res = second_brain.add_folder(body.path, label=body.label)
        except ResourceAdmissionDenied as exc:
            return JSONResponse(status_code=503, content={"ok": False, "detail": exc.as_dict()})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**res, **second_brain.get_status()}

    @router.post("/api/brain/notes/upload", dependencies=[Depends(require_auth)])
    async def post_brain_note_upload(body: BrainUploadRequest) -> dict[str, Any]:
        raw_bytes = b""
        if body.data_base64:
            b64 = body.data_base64.split(",", 1)[1] if body.data_base64.startswith("data:") else body.data_base64
            try:
                raw_bytes = base64.b64decode(b64, validate=False)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
        elif body.content is not None:
            raw_bytes = body.content.encode("utf-8")
        else:
            raise HTTPException(status_code=422, detail="Either content or data_base64 is required")
        try:
            note = second_brain.ingest_uploaded_file(
                body.filename,
                raw_bytes,
                folder_label=body.folder_label,
                extra_tags=body.tags,
            )
        except ResourceAdmissionDenied as exc:
            return JSONResponse(status_code=503, content={"ok": False, "detail": exc.as_dict()})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "note": note}

    @router.delete("/api/brain/notes/{note_id}", dependencies=[Depends(require_auth)])
    async def delete_brain_note(note_id: int) -> dict[str, Any]:
        note_key = None
        try:
            conn = second_brain._connect()
            try:
                row = conn.execute("SELECT note_key FROM notes WHERE id = ?", (int(note_id),)).fetchone()
                if row:
                    note_key = str(row["note_key"])
            finally:
                conn.close()
        except Exception:
            pass
        ok = second_brain.delete_note(note_id)
        if ok and note_key:
            try:
                await asyncio.to_thread(vector_engine.delete_document, f"brain_note:{note_key}")
            except Exception:
                pass
        return {"ok": ok}

    @router.post("/api/memory/forget", dependencies=[Depends(require_auth)])
    async def post_memory_forget(body: ForgetRequest) -> dict[str, Any]:
        if not resolved_live:
            removed = store.forget_overlay(body.query)
            return {"ok": True, "removed": removed}
        removed = await run_learn_forget(body.query)
        return {"ok": True, "removed": removed}

    @router.post("/api/memory/link", dependencies=[Depends(require_auth)])
    async def post_memory_link(body: LinkEdgeRequest) -> dict[str, Any]:
        if not resolved_live:
            edge = store.link_overlay(
                cause=body.cause,
                relation=body.relation,
                effect=body.effect,
                confidence=body.confidence,
            )
            return {"ok": True, "edge": edge}

        edge = await run_graph_link(body.cause, body.relation, body.effect, body.confidence)
        if edge is None:
            raise HTTPException(
                status_code=502,
                detail="friday-graph link failed in live mode",
            )
        return {"ok": True, "edge": edge}

    @router.post("/api/sim", dependencies=[Depends(require_auth)])
    async def post_sim(body: SimRequest) -> StreamingResponse:
        async def event_stream() -> AsyncIterator[str]:
            if resolved_live:
                chains = await run_graph_predict(body.scenario)
                if not chains:
                    chains = store.predict_chain(body.scenario)
            else:
                chains = store.predict_chain(body.scenario)

            matched_count = sum(len(c.get("chain", [])) for c in chains)
            model_name = "friday-sim-live" if resolved_live else "local-bfs-preview"

            yield _sse_event(
                "telemetry",
                {
                    "scenario": body.scenario,
                    "matched_count": matched_count,
                    "model": model_name,
                },
            )
            yield _sse_event("cascade", {"chains": chains})

            if resolved_live:
                sim_out = await run_sim(body.scenario)
                if sim_out is not None:
                    yield _sse_event(
                        "response",
                        {
                            "scenario": body.scenario,
                            "model": str(sim_out.get("model", model_name)),
                            "friday_response": str(sim_out.get("friday_response", "")),
                            "preview": False,
                        },
                    )
                    return

            if chains:
                summary_lines = [
                    f"- {step['from']} --[{step['relation']}]--> {step['to']} (conf {step['confidence']})"
                    for item in chains
                    for step in item["chain"]
                ]
                preview_text = (
                    f"[LOCAL PREVIEW] Domino trace for '{body.scenario}' across "
                    f"{matched_count} causal link(s):\n" + "\n".join(summary_lines)
                )
            else:
                preview_text = (
                    f"[LOCAL PREVIEW] No direct causal edges matched '{body.scenario}' in local snapshot."
                )

            yield _sse_event(
                "response",
                {
                    "scenario": body.scenario,
                    "model": model_name,
                    "friday_response": preview_text,
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.post("/api/council", dependencies=[Depends(require_auth)])
    async def post_council(body: CouncilRequest) -> StreamingResponse:
        context_parts: list[str] = []
        if body.include_campus:
            campus = store.get_campus()
            context_parts.append(
                f"Campus: {json.dumps(campus)}" if campus else "Campus: no cached campus data"
            )
        if body.include_graph:
            graph = store.get_memory_graph(q=body.topic)
            context_parts.append(
                f"Graph: {len(graph['rules'])} rules, {len(graph['edges'])} edges"
            )
        if body.include_health:
            profile = store.get_profile()
            metrics = (profile or {}).get("user", {}).get("metrics", {})
            context_parts.append(f"Health/Profile: {json.dumps(metrics)}")

        hybrid_sources: list[dict[str, Any]] = []
        if ctx.hybrid_intelligence is not None:
            try:
                hybrid_out = await ctx.hybrid_intelligence.orchestrate(
                    body.topic,
                    module="council",
                    allow_external=resolved_live,
                )
                synth = str(hybrid_out.get("synthesis_context") or "").strip()
                if synth and hybrid_out.get("evidence"):
                    context_parts.append(synth[:1800])
                    hybrid_sources = [
                        {
                            "title": e.get("title"),
                            "url": e.get("url"),
                            "publisher": e.get("publisher"),
                            "source_class": e.get("source_class"),
                        }
                        for e in (hybrid_out.get("evidence") or [])[:5]
                    ]
            except Exception:
                pass

        full_topic = body.topic if not context_parts else f"{body.topic}\n\nContext:\n" + "\n".join(context_parts)

        async def event_stream() -> AsyncIterator[str]:
            if hybrid_sources:
                yield _sse_event("sources", {"sources": hybrid_sources})
            if resolved_live:
                models = await run_verify_arbitrage()
                if not models:
                    models = [
                        {"id": "architect-live", "status": "ready", "latency_ms": 120},
                        {"id": "skeptic-live", "status": "ready", "latency_ms": 145},
                        {"id": "friday-prime", "status": "ready", "latency_ms": 110},
                    ]
                yield _sse_event("models", {"models": models})

                council_out = await run_council(full_topic)
                if isinstance(council_out, dict):
                    for key, ev in (
                        ("architect", "architect"),
                        ("red_team", "red_team"),
                        ("friday_prime_verdict", "verdict"),
                    ):
                        part = council_out.get(key, {})
                        yield _sse_event(
                            ev,
                            {
                                "model": str(part.get("model", ev)),
                                "latency_ms": int(part.get("latency_ms", 0)),
                                "response": str(part.get("response", "")),
                                "preview": False,
                            },
                        )
                    return

            yield _sse_event(
                "models",
                {
                    "models": [
                        {"id": "snapshot-architect", "status": "preview", "latency_ms": 12},
                        {"id": "snapshot-skeptic", "status": "preview", "latency_ms": 14},
                        {"id": "snapshot-friday-prime", "status": "preview", "latency_ms": 10},
                    ]
                },
            )
            ctx_note = f" (context: {', '.join(context_parts)})" if context_parts else ""
            yield _sse_event(
                "architect",
                {
                    "model": "snapshot-architect",
                    "latency_ms": 12,
                    "response": f"[LOCAL PREVIEW] Structural plan for '{body.topic}'{ctx_note}:\n- Define measurable success criteria\n- Isolate irreversible changes behind dry-run checks",
                    "preview": True,
                },
            )
            yield _sse_event(
                "red_team",
                {
                    "model": "snapshot-skeptic",
                    "latency_ms": 14,
                    "response": f"[LOCAL PREVIEW] Failure modes for '{body.topic}':\n- Watch for silent stale cache assumptions\n- Verify rollback path before execution",
                    "preview": True,
                },
            )
            yield _sse_event(
                "verdict",
                {
                    "model": "snapshot-friday-prime",
                    "latency_ms": 10,
                    "response": f"[LOCAL PREVIEW] Consensus verdict on '{body.topic}':\n1. Run preflight validation on target state\n2. Execute primary milestone with telemetry check",
                    "preview": True,
                },
            )

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @router.get("/api/pocketdock/tasks", dependencies=[Depends(require_auth)])
    async def get_pocketdock_tasks() -> dict[str, Any]:
        result = await pocketdock_repository.list_tasks()
        return {"ok": True, **result}

    @router.post("/api/pocketdock/push", dependencies=[Depends(require_auth)])
    async def post_pocketdock_push(body: PocketDockPushRequest) -> dict[str, Any]:
        try:
            return {"ok": True, **(await pocketdock_repository.push_tasks(body.tasks))}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/tasks/nl", dependencies=[Depends(require_auth)])
    async def post_tasks_natural_language(request: Request) -> dict[str, Any]:
        import re as _re
        from task_intelligence import TaskIntelligenceService

        payload = await request.json()
        text = str(payload.get("text") or "").strip()
        thread_id = str(payload.get("thread_id") or "").strip() or None
        surface = str(payload.get("client_surface") or "aoi_web").strip() or "aoi_web"
        svc = TaskIntelligenceService(pocketdock_repository)
        res = await svc.execute_natural_language(text, thread_id=thread_id, client_surface=surface)
        rem_svc = ctx.reminder_service
        if rem_svc is not None and res.get("ok") and not res.get("needs_clarification"):
            task_obj = res.get("task")
            if isinstance(task_obj, dict) and task_obj.get("id"):
                tid = str(task_obj["id"])
                status_u = str(task_obj.get("statusName") or "").upper()
                if status_u in ("DONE", "CANCELLED"):
                    rem_svc.cancel_reminders_for_task(tid, source_interface=surface)
                else:
                    notes_s = str(task_obj.get("notes") or "")
                    rem_m = _re.search(r"\[reminder_at:(\d+)\]", notes_s)
                    rec_m = _re.search(r"\[recurrence:([^\]]+)\]", notes_s)
                    sched_ms = int(rem_m.group(1)) if rem_m else (int(task_obj["dueAt"]) if task_obj.get("dueAt") else None)
                    if sched_ms is not None:
                        rem_svc.sync_task_reminder(
                            task_id=tid,
                            title=str(task_obj.get("title") or "Reminder"),
                            scheduled_at_ms=sched_ms,
                            rrule=rec_m.group(1).strip() if rec_m else None,
                            source_interface=surface,
                        )
        return res

    @router.get("/api/tasks/reminders/due", dependencies=[Depends(require_auth)])
    async def get_due_task_reminders(window_minutes: int = Query(default=10, ge=1, le=120)) -> dict[str, Any]:
        from task_intelligence import TaskIntelligenceService
        from unified_pos import UnifiedPersonalOS

        svc = TaskIntelligenceService(pocketdock_repository)
        res = await svc.get_due_reminders(window_minutes=window_minutes)
        if personal_os is not None and res.get("reminders"):
            upos = UnifiedPersonalOS(
                pocketdock_repository=pocketdock_repository,
                personal_os=personal_os,
                reminder_service=ctx.reminder_service,
            )
            filtered = upos.filter_unacked_reminders(res["reminders"])
            # Exclude tasks whose canonical reminder was already acknowledged/cancelled/completed
            rem_svc = ctx.reminder_service
            if rem_svc is not None and filtered:
                cleaned = []
                for item in filtered:
                    tid = str(item.get("task_id") or "")
                    if tid:
                        rems = rem_svc.list_reminders(task_id=tid, include_muted=True, page_size=10)["items"]
                        if rems and all(
                            r.get("muted") or r.get("lifecycle_state") in ("acknowledged", "completed", "cancelled", "snoozed")
                            for r in rems
                        ):
                            continue
                    cleaned.append(item)
                filtered = cleaned
            res["reminders"] = filtered
            res["count"] = len(res["reminders"])
        return res

    @router.post("/api/tasks/reminders/ack", dependencies=[Depends(require_auth)])
    async def post_ack_task_reminder(request: Request) -> dict[str, Any]:
        from unified_pos import UnifiedPersonalOS

        payload = await request.json()
        dedup_key = str(payload.get("dedup_key") or "").strip()
        task_id = str(payload.get("task_id") or "").strip()
        reminder_id = str(payload.get("reminder_id") or "").strip()
        surface = str(payload.get("client_surface") or "desktop_notch").strip()
        if not dedup_key and not reminder_id:
            raise HTTPException(status_code=422, detail="dedup_key or reminder_id is required")
        upos = UnifiedPersonalOS(
            pocketdock_repository=pocketdock_repository,
            personal_os=personal_os,
            reminder_service=ctx.reminder_service,
        )
        res = (
            upos.record_reminder_ack(dedup_key, task_id=task_id, surface=surface)
            if dedup_key
            else {"ok": True, "acknowledged": True}
        )
        # Keep canonical ReminderService synchronized when acked through legacy task endpoint
        rem_svc = ctx.reminder_service
        if rem_svc is not None:
            targets: list[str] = [reminder_id] if reminder_id else []
            if not targets and task_id:
                listed = rem_svc.list_reminders(task_id=task_id, include_muted=False, page_size=20)
                targets = [it["id"] for it in listed["items"] if it["lifecycle_state"] not in ("completed", "cancelled")]
            for rid in targets:
                try:
                    rem_svc.acknowledge_reminder(rid, via=surface)
                except KeyError:
                    pass
        return res

    @router.post("/api/tasks/{task_id}/snooze", dependencies=[Depends(require_auth)])
    async def post_task_snooze(task_id: str, request: Request) -> dict[str, Any]:
        from task_intelligence import TaskIntelligenceService

        payload = await request.json()
        mins = int(payload.get("minutes") or 15)
        surface = str(payload.get("client_surface") or "web").strip()
        svc = TaskIntelligenceService(pocketdock_repository)
        res = await svc.snooze_task(task_id, minutes=mins)
        rem_svc = ctx.reminder_service
        if rem_svc is not None and res.get("ok"):
            listed = rem_svc.list_reminders(task_id=task_id, include_muted=False, page_size=20)
            for it in listed["items"]:
                if it["lifecycle_state"] not in ("completed", "cancelled"):
                    try:
                        rem_svc.snooze_reminder(it["id"], minutes=mins, source_interface=surface)
                    except KeyError:
                        pass
        return res

    @router.post("/api/tasks/{task_id}/complete", dependencies=[Depends(require_auth)])
    async def post_task_complete(task_id: str) -> dict[str, Any]:
        from task_intelligence import TaskIntelligenceService

        listed = await pocketdock_repository.list_tasks()
        match = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == task_id), None)
        if not match:
            raise HTTPException(status_code=404, detail="Task not found")
        svc = TaskIntelligenceService(pocketdock_repository)
        res = await svc.execute_natural_language(f"selesaikan {match['title']}", client_surface="notch_action")
        rem_svc = ctx.reminder_service
        if rem_svc is not None and res.get("ok") and not res.get("needs_clarification"):
            rem_svc.cancel_reminders_for_task(task_id, source_interface="notch_action")
        return res

    @router.get("/api/voice/voices")
    async def get_voice_catalog() -> dict[str, Any]:
        return {
            "ok": True,
            "voices": get_active_voice_catalog(),
            "canonical": get_canonical_voice_config(),
            "provider_status": get_voice_provider_status(),
        }

    @router.get("/api/voice/config")
    async def get_voice_config() -> dict[str, Any]:
        return {
            "ok": True,
            "config": get_canonical_voice_config(),
            "provider_status": get_voice_provider_status(),
            "voices": get_active_voice_catalog(),
        }

    @router.post("/api/voice/provider")
    async def post_voice_provider_switch(body: VoiceProviderSwitchRequest) -> dict[str, Any]:
        try:
            st = set_runtime_voice_provider(
                voice_provider=body.voice_provider,
                deepgram_voice=body.deepgram_voice,
                endpointing_ms=body.endpointing_ms,
            )
            return {
                "ok": True,
                "provider_status": st,
                "config": get_canonical_voice_config(),
                "voices": get_active_voice_catalog(),
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/voice/stt/usage")
    async def post_voice_stt_usage(body: VoiceSttUsageReportRequest) -> dict[str, Any]:
        return VOICE_USAGE_LEDGER.record_stt_session(
            provider=body.provider,
            model_id=body.model_id,
            project_id=body.project_id or get_deepgram_project_id(),
            language=body.language,
            streaming=body.streaming,
            connection_duration_ms=body.connection_duration_ms,
            audio_duration_ms=body.audio_duration_ms,
            transcript_chars=body.transcript_chars,
            first_partial_ms=body.first_partial_ms,
            latency_ms=body.latency_ms,
            status=body.status,
            error_code=body.error_code,
            provider_request_id=body.provider_request_id,
            session_id=body.session_id,
            conversation_id=body.conversation_id,
            client_id=body.client_id,
            surface=body.surface,
        )

    @router.get("/api/voice/diagnostics")
    async def get_voice_resource_diagnostics() -> dict[str, Any]:
        return get_voice_diagnostics()

    @router.get("/api/voice/usage")
    async def get_voice_usage_ledger(
        date: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        return VOICE_USAGE_LEDGER.summary_and_recent(date_wib=date, limit=limit)

    @router.get("/api/voice/usage/{request_id}")
    async def get_voice_usage_request(request_id: str) -> dict[str, Any]:
        rec = VOICE_USAGE_LEDGER.get_request(request_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Voice usage request not found")
        return {"ok": True, "request": rec}

    @router.post("/api/voice/cancel")
    async def post_voice_cancel(body: VoiceCancelRequest | None = None) -> dict[str, Any]:
        req = body or VoiceCancelRequest()
        return await cancel_active_tts(
            request_id=req.request_id,
            response_id=req.response_id,
            conversation_id=req.conversation_id,
            client_id=req.client_id,
            reason=req.reason,
            played_audio_duration_ms=req.played_audio_duration_ms,
        )

    @router.post("/api/voice/cache/warm-static", dependencies=[Depends(require_auth)])
    async def post_voice_cache_warm_static(
        body: VoiceWarmStaticCacheRequest | None = None,
    ) -> dict[str, Any]:
        req = body or VoiceWarmStaticCacheRequest()
        return await warm_static_phrase_cache(phrases=req.phrases, max_phrases=req.max_phrases)

    @router.post("/api/voice/resources/validate", dependencies=[Depends(require_auth)])
    async def post_voice_resources_validate(
        body: VoiceResourceValidateRequest | None = None,
    ) -> dict[str, Any]:
        rid = body.resource_id if body else None
        return await VOICE_RESOURCE_MANAGER.validate_resource(rid)

    @router.post("/api/voice/resources/select", dependencies=[Depends(require_auth)])
    async def post_voice_resources_select(body: VoiceResourceSelectRequest) -> dict[str, Any]:
        try:
            return VOICE_RESOURCE_MANAGER.set_active_resource(body.resource_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/api/voice/cache/clear", dependencies=[Depends(require_auth)])
    async def post_voice_cache_clear(body: VoiceCacheClearRequest | None = None) -> dict[str, Any]:
        ns = (body.namespace if body else "all").strip().lower()
        if ns not in {"all", "static", "turns", "session", "dynamic_text"}:
            raise HTTPException(status_code=400, detail="Invalid cache namespace")
        cleared = VOICE_RESOURCE_MANAGER.cache.clear(ns)
        return {"ok": True, "namespace": ns, **cleared, "cache": VOICE_RESOURCE_MANAGER.cache.stats()}

    @router.post("/api/voice/playback/claim")
    async def post_voice_playback_claim(body: VoicePlaybackClaimRequest) -> dict[str, Any]:
        return PLAYBACK_COORDINATOR.claim_playback(
            response_id=body.response_id,
            client_id=body.client_id,
            surface=body.surface,
            multi_device=body.multi_device,
        )

    @router.post("/api/voice/playback/state")
    async def post_voice_playback_state(body: VoicePlaybackStateRequest) -> dict[str, Any]:
        res = PLAYBACK_COORDINATOR.update_state(
            response_id=body.response_id,
            client_id=body.client_id,
            state=body.state,
            reason=body.reason,
        )
        st_norm = (body.state or "").strip().lower()
        if st_norm in {"cancelled", "barge_in", "interrupted"}:
            cancel_res = await cancel_active_tts(
                request_id=body.request_id,
                response_id=body.response_id,
                client_id=body.client_id,
                reason=body.reason or st_norm,
                played_audio_duration_ms=body.played_audio_duration_ms,
            )
            res["generation_cancelled"] = cancel_res.get("active_generation_aborted", False)
            res["ledger_update"] = cancel_res.get("ledger_update")
        else:
            res["ledger_update"] = VOICE_USAGE_LEDGER.update_playback_metrics(
                request_id=body.request_id,
                response_id=body.response_id,
                state=st_norm,
                played_audio_duration_ms=body.played_audio_duration_ms,
                cancel_reason=body.reason or None,
            )
        return res

    @router.get("/api/voice/playback/state")
    async def get_voice_playback_state() -> dict[str, Any]:
        return PLAYBACK_COORDINATOR.snapshot()

    @router.get("/api/vector/status")
    async def get_vector_status() -> dict[str, Any]:
        return await asyncio.to_thread(vector_engine.get_status)

    @router.get("/api/ocr/status")
    async def get_ocr_engine_status() -> dict[str, Any]:
        from ocr_engine import get_ocr_status

        return get_ocr_status()

    @router.post("/api/ocr/extract", dependencies=[Depends(require_auth)])
    async def post_ocr_extract(body: OcrExtractRequest) -> dict[str, Any]:
        import base64 as _b64

        from ocr_engine import extract_pdf_with_ocr, ocr_image_bytes

        raw_b64 = body.data_base64.split(",", 1)[1] if "," in body.data_base64 else body.data_base64
        try:
            raw_bytes = _b64.b64decode(raw_b64, validate=False)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Invalid base64 payload: {exc}") from exc
        is_pdf = body.mime_type.lower() == "application/pdf" or body.filename.lower().endswith(".pdf")
        try:
            if is_pdf:
                return await asyncio.to_thread(
                    extract_pdf_with_ocr,
                    raw_bytes,
                    resource_coordinator=resource_coordinator,
                )
            return await asyncio.to_thread(
                ocr_image_bytes,
                raw_bytes,
                resource_coordinator=resource_coordinator,
            )
        except ResourceAdmissionDenied as exc:
            return JSONResponse(status_code=503, content={"ok": False, **exc.as_dict()})

    @router.post("/api/vector/sync", dependencies=[Depends(require_auth)])
    async def post_vector_sync(force: bool = Query(default=False)) -> dict[str, Any]:
        result = await asyncio.to_thread(
            vector_engine.sync_all,
            learning_engine=learning_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            store=store,
            force=force,
        )
        if result.get("resource_denied"):
            return JSONResponse(status_code=503, content=result)
        return result

    @router.get("/api/vector/search")
    async def get_vector_search(
        q: str = Query(..., min_length=2, max_length=240),
        kind: str | None = Query(default=None),
        limit: int = Query(default=8, ge=1, le=20),
    ) -> dict[str, Any]:
        kinds = [k.strip() for k in kind.split(",") if k.strip()] if kind else None
        fts_hits: list[dict[str, Any]] = []
        if not kinds or "brain_note" in kinds:
            try:
                if second_brain.db_path.is_file():
                    for n in second_brain.list_notes(query=q, limit=6):
                        fts_hits.append(
                            {
                                "doc_key": f"brain_note:{n.get('note_key')}",
                                "kind": "brain_note",
                                "title": str(n.get("title") or ""),
                                "text": str(n.get("excerpt") or ""),
                                "meta": {"folder_label": n.get("folder_label")},
                            }
                        )
            except Exception:
                pass
        if not kinds or "personal_fact" in kinds:
            try:
                if learning_engine.db_path.is_file():
                    for f in learning_engine.recall_personal_facts(q, limit=6):
                        fts_hits.append(
                            {
                                "doc_key": f"personal_fact:{f['id']}",
                                "kind": "personal_fact",
                                "title": f"Personal ({f.get('category', 'context')})",
                                "text": str(f.get("fact") or ""),
                                "meta": {"category": f.get("category")},
                            }
                        )
            except Exception:
                pass
        results, mode = await asyncio.to_thread(
            vector_engine.hybrid_search,
            q,
            kinds=kinds,
            fts_candidates=fts_hits,
            top_k=limit,
            use_reranker=True,
        )
        return {"ok": True, "query": q, "mode": mode, "count": len(results), "results": results}

    def _build_voice_headers(meta: dict[str, str]) -> dict[str, str]:
        headers = {
            "Cache-Control": "no-store",
            "X-Friday-Voice-Provider": meta.get("provider", "gemini"),
            "X-Friday-Voice-Engine": meta.get("engine", "gemini"),
            "X-Friday-Voice-Id": meta.get("voice_id", "gemini:Aoede"),
            "X-Friday-Voice-Name": meta.get("voice_name", "Aoede"),
            "X-Friday-Voice-Language": meta.get("language", "en-GB"),
            "X-Friday-Voice-Accent": meta.get("accent", "British English"),
            "X-Friday-Voice-Model": meta.get("model", "gemini-3.8-flash-lite-tts"),
            "X-Friday-Voice-Resource": meta.get("resource_id", ""),
            "X-Friday-Voice-Sample-Rate": meta.get("sample_rate", "24000"),
            "X-Friday-Voice-Cached": meta.get("cached", "0"),
            "X-Friday-Voice-Cache-Layer": meta.get("cache_layer", "miss"),
            "X-Friday-Voice-Cache-Policy": meta.get("cache_policy", "exact_turn"),
            "X-Friday-Voice-Fallback": "none",
        }
        if meta.get("ttfa_ms"):
            headers["X-Friday-Voice-TTFA-Ms"] = meta["ttfa_ms"]
        if meta.get("request_id"):
            headers["X-Friday-Voice-Request-Id"] = meta["request_id"]
        if meta.get("response_id"):
            headers["X-Friday-Response-Id"] = meta["response_id"]
        return headers

    @router.post("/api/voice/tts")
    async def post_voice_tts(body: VoiceTtsRequest) -> Response:
        try:
            audio_bytes, media_type, meta = await synthesize_speech_with_meta(
                body.text,
                lang=body.lang,
                voice_id=body.voice_id,
                rate=body.rate,
                response_id=body.response_id,
                conversation_id=body.conversation_id,
                turn_id=body.turn_id,
                client_id=body.client_id,
                surface=body.surface,
                intent_kind=body.intent_kind,
                priority=body.priority,
                user_text=body.user_text,
                user_requested_detail=body.user_requested_detail,
            )
        except VoiceTtsUnavailableError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
        if not audio_bytes:
            return JSONResponse(
                status_code=503,
                content=VoiceTtsUnavailableError(
                    "Friday's Gemini Aoede voice service returned empty audio."
                ).to_payload(),
            )
        return Response(
            content=audio_bytes,
            media_type=media_type,
            headers=_build_voice_headers(meta),
        )

    @router.post("/api/voice/tts/stream")
    async def post_voice_tts_stream(request: Request, body: VoiceTtsRequest) -> Response:
        try:
            pcm_stream, meta = await stream_active_tts_pcm(
                body.text,
                voice_id=body.voice_id,
                response_id=body.response_id,
                conversation_id=body.conversation_id,
                turn_id=body.turn_id,
                client_id=body.client_id,
                surface=body.surface,
                intent_kind=body.intent_kind,
                priority=body.priority,
                user_text=body.user_text,
                user_requested_detail=body.user_requested_detail,
            )
        except VoiceTtsUnavailableError as exc:
            return JSONResponse(status_code=exc.status_code, content=exc.to_payload())
        sr = meta.get("sample_rate", "24000")
        req_id = meta.get("request_id", "")

        async def _disconnect_aware_stream() -> AsyncIterator[bytes]:
            try:
                async for chunk in pcm_stream:
                    if await request.is_disconnected():
                        if req_id:
                            await cancel_active_tts(
                                request_id=req_id,
                                response_id=body.response_id,
                                client_id=body.client_id,
                                reason="client_disconnected",
                            )
                        break
                    yield chunk
            except asyncio.CancelledError:
                if req_id:
                    await cancel_active_tts(
                        request_id=req_id,
                        response_id=body.response_id,
                        client_id=body.client_id,
                        reason="stream_cancelled",
                    )
                raise

        return StreamingResponse(
            _disconnect_aware_stream(),
            media_type=f"audio/L16; rate={sr}; channels=1",
            headers=_build_voice_headers(meta),
        )

    @router.get("/api/voice/stt/providers")
    async def get_voice_stt_providers() -> dict[str, Any]:
        from stt_providers import CloudSttRouter

        router_inst = CloudSttRouter()
        return {"ok": True, "providers": router_inst.list_capabilities()}

    @router.websocket("/api/voice/stt/stream")
    async def ws_voice_stt_stream(
        websocket: WebSocket,
        lang: str = Query(default="en-US"),
        endpointing: int = Query(default=350, ge=150, le=2000),
        hotwords: str = Query(default=""),
        client_id: str = Query(default="web_app"),
    ) -> None:
        """Real-time Deepgram Nova-3 WebSocket proxy for Web/Desktop clients (keeps API key server-side)."""
        await websocket.accept()
        dg_key = get_deepgram_api_key()
        if not dg_key:
            await websocket.send_json({"type": "error", "code": "deepgram_not_configured", "message": "Deepgram API key not configured."})
            await websocket.close(code=1011)
            return

        import urllib.parse as _up
        import websockets as _ws_lib

        terms = build_deepgram_keyterms(hotwords_csv=hotwords)
        params = build_deepgram_listen_params(
            language=lang,
            endpointing_ms=endpointing,
            streaming=True,
            keyterms=terms,
        )
        dg_url = f"{DEEPGRAM_LISTEN_WS_URL}?{_up.urlencode(params)}"
        await websocket.send_json(
            {
                "type": "connecting_provider",
                "provider": "deepgram_nova3",
                "model": "nova-3",
                "endpointing_ms": endpointing,
                "keyterms_count": len(terms),
            }
        )
        t_start = time.perf_counter()
        first_partial_ms: float | None = None
        acc = DeepgramNova3TranscriptAccumulator()
        dg_req_id = ""
        audio_bytes_sent = 0
        final_chars = 0
        session_status = "completed"
        err_code: str | None = None

        try:
            async with _ws_lib.connect(
                dg_url,
                additional_headers={"Authorization": f"Token {dg_key}"},
                open_timeout=8.0,
                ping_interval=10.0,
            ) as dg_ws:
                await websocket.send_json({"type": "listening", "provider": "deepgram_nova3", "model": "nova-3"})

                async def _pump_client_to_dg() -> None:
                    nonlocal audio_bytes_sent, session_status
                    try:
                        while True:
                            msg = await websocket.receive()
                            if msg["type"] == "websocket.disconnect":
                                session_status = "cancelled"
                                break
                            if msg.get("bytes"):
                                chunk = msg["bytes"]
                                audio_bytes_sent += len(chunk)
                                await dg_ws.send(chunk)
                            elif msg.get("text"):
                                try:
                                    ctrl = json.loads(msg["text"])
                                except json.JSONDecodeError:
                                    ctrl = {}
                                ctype = str(ctrl.get("type") or "").lower()
                                if ctype in {"finalize", "stop", "close"}:
                                    await dg_ws.send(json.dumps({"type": "CloseStream"}))
                                    break
                                if ctype == "keepalive":
                                    await dg_ws.send(json.dumps({"type": "KeepAlive"}))
                    except WebSocketDisconnect:
                        session_status = "cancelled"
                    except Exception:
                        pass
                    finally:
                        try:
                            await dg_ws.send(json.dumps({"type": "CloseStream"}))
                        except Exception:
                            pass

                async def _pump_dg_to_client() -> None:
                    nonlocal first_partial_ms, dg_req_id, final_chars
                    try:
                        async for raw in dg_ws:
                            if not isinstance(raw, str):
                                continue
                            try:
                                obj = json.loads(raw)
                            except json.JSONDecodeError:
                                continue
                            upd = acc.feed_message(obj)
                            if upd is None:
                                continue
                            if upd.event_kind == "metadata":
                                dg_req_id = str(upd.provider_metadata.get("request_id") or dg_req_id)
                                continue
                            if upd.event_kind == "vad_speech_started":
                                await websocket.send_json({"type": "speech_started", "provider": "deepgram_nova3"})
                                continue
                            if first_partial_ms is None and upd.raw_transcript:
                                first_partial_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
                            if upd.event_kind == "utterance_final":
                                final_chars += len(upd.full_utterance)
                                await websocket.send_json(
                                    {
                                        "type": "final_transcription",
                                        "provider": "deepgram_nova3",
                                        "model": "nova-3",
                                        "text": upd.full_utterance,
                                        "raw_transcript": upd.raw_transcript,
                                        "finalized_segments": upd.finalized_segments,
                                        "speech_final": True,
                                        "confidence": upd.confidence,
                                        "words": upd.words,
                                        "provider_metadata": upd.provider_metadata,
                                    }
                                )
                            else:
                                await websocket.send_json(
                                    {
                                        "type": "partial_transcription",
                                        "provider": "deepgram_nova3",
                                        "model": "nova-3",
                                        "text": upd.raw_transcript,
                                        "raw_transcript": upd.raw_transcript,
                                        "interim_transcript": upd.interim_transcript,
                                        "finalized_segments": upd.finalized_segments,
                                        "is_final_segment": upd.is_final,
                                        "speech_final": False,
                                        "confidence": upd.confidence,
                                        "words": upd.words,
                                    }
                                )
                    except Exception:
                        pass

                t_in = asyncio.create_task(_pump_client_to_dg())
                t_out = asyncio.create_task(_pump_dg_to_client())
                await asyncio.wait({t_in, t_out}, return_when=asyncio.ALL_COMPLETED)
                flushed = acc.flush_pending()
                if flushed and flushed.full_utterance:
                    final_chars += len(flushed.full_utterance)
                    try:
                        await websocket.send_json(
                            {
                                "type": "final_transcription",
                                "provider": "deepgram_nova3",
                                "model": "nova-3",
                                "text": flushed.full_utterance,
                                "raw_transcript": flushed.raw_transcript,
                                "finalized_segments": flushed.finalized_segments,
                                "speech_final": True,
                                "confidence": flushed.confidence,
                                "words": flushed.words,
                                "provider_metadata": flushed.provider_metadata,
                            }
                        )
                    except Exception:
                        pass
        except Exception as exc:
            session_status = "error"
            err_code = type(exc).__name__
            try:
                await websocket.send_json(
                    {
                        "type": "provider_disconnected",
                        "provider": "deepgram_nova3",
                        "error": f"Deepgram Nova-3 connection error ({type(exc).__name__})",
                    }
                )
            except Exception:
                pass
        finally:
            conn_ms = round((time.perf_counter() - t_start) * 1000.0, 1)
            audio_ms = int(round((audio_bytes_sent / 32000.0) * 1000.0))
            VOICE_USAGE_LEDGER.record_stt_session(
                provider="deepgram_nova3",
                model_id="nova-3",
                project_id=get_deepgram_project_id(),
                language=lang,
                streaming=True,
                connection_duration_ms=conn_ms,
                audio_duration_ms=audio_ms,
                transcript_chars=final_chars,
                first_partial_ms=first_partial_ms,
                latency_ms=conn_ms,
                status=session_status,
                error_code=err_code,
                provider_request_id=dg_req_id,
                client_id=client_id,
                surface="web_ws_stt",
            )
            try:
                await websocket.close()
            except Exception:
                pass

    @router.post("/api/voice/stt")
    async def post_voice_stt(
        request: Request,
        lang: str = Query(default="id-ID"),
        hotwords: str = Query(default=""),
        provider: str = Query(default="auto"),
        privacy_mode: str = Query(default="cloud_first"),
    ) -> dict[str, Any]:
        raw_audio = await request.body()
        if len(raw_audio) > 12 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio clip too large (max 12MB)")
        # If WAV audio arrives and cloud_first/hybrid is requested, route via CloudSttRouter (Deepgram -> Groq -> Gemini)
        if raw_audio[:4] == b"RIFF" and not os.getenv("PYTEST_CURRENT_TEST"):
            from stt_providers import CloudSttRouter

            ev = await CloudSttRouter().transcribe_wav(
                raw_audio,
                lang=lang,
                hotwords=hotwords,
                preferred_provider=provider,
                privacy_mode=privacy_mode,
            )
            payload = {
                "ok": ev.ok,
                "text": ev.final_transcript,
                "raw_transcript": ev.raw_transcript,
                "engine": ev.provider,
                "provider": ev.provider,
                "model": ev.model,
                "language": ev.language,
                "confidence": ev.confidence,
                "latency_ms": ev.latency_ms,
                "audio_duration_ms": ev.audio_duration_ms,
                "used_fallback": ev.used_fallback,
                "error": ev.error,
            }
            if not ev.ok:
                return JSONResponse(status_code=422, content=payload)
            return payload

        result = await transcribe_audio(raw_audio, lang=lang, hotwords=hotwords)
        if not result.get("ok"):
            return JSONResponse(status_code=422, content=result)
        return result

    @router.get("/api/openclaw/capabilities")
    async def get_openclaw_capabilities(refresh: bool = Query(default=False)) -> dict[str, Any]:
        assert ctx.openclaw_bridge is not None
        return await asyncio.to_thread(
            ctx.openclaw_bridge.discover_capabilities,
            force=refresh,
            allow_stale=not refresh,
        )

    @router.get("/api/capabilities/registry")
    async def get_capabilities_registry(refresh: bool = Query(default=False)) -> dict[str, Any]:
        assert ctx.openclaw_bridge is not None
        return await asyncio.to_thread(
            ctx.openclaw_bridge.build_unified_registry,
            force_refresh=refresh,
            ops_engine=ops_engine,
            artifact_enabled=ctx.artifact_service is not None,
        )

    @router.post("/api/openclaw/refresh", dependencies=[Depends(require_auth)])
    async def post_openclaw_refresh() -> dict[str, Any]:
        assert ctx.openclaw_bridge is not None
        return await asyncio.to_thread(ctx.openclaw_bridge.refresh)

    @router.post("/api/openclaw/plugins/{plugin_id}/authorization", dependencies=[Depends(require_auth)])
    async def post_openclaw_plugin_authorization(
        plugin_id: str,
        body: OpenClawPluginAuthorizationRequest,
    ) -> JSONResponse:
        assert ctx.openclaw_bridge is not None
        result = await asyncio.to_thread(
            ctx.openclaw_bridge.set_plugin_authorization,
            plugin_id,
            body.authorized,
        )
        status_code = 200 if result.get("ok") else (403 if result.get("error") == "aoi_primary_owner" else 422)
        return JSONResponse(status_code=status_code, content=result)

    @router.post("/api/openclaw/plugins/{plugin_id}/enabled", dependencies=[Depends(require_auth)])
    async def post_openclaw_plugin_enabled(
        plugin_id: str,
        body: OpenClawPluginEnabledRequest,
    ) -> JSONResponse:
        assert ctx.openclaw_bridge is not None
        result = await ctx.openclaw_bridge.set_openclaw_plugin_enabled(plugin_id, body.enabled)
        status_code = 200 if result.get("ok") else (403 if result.get("error") == "aoi_primary_owner" else 422)
        return JSONResponse(status_code=status_code, content=result)

    @router.post("/api/capabilities/disable", dependencies=[Depends(require_auth)])
    async def post_capability_disable(body: CapabilityDisableRequest) -> JSONResponse:
        assert ctx.openclaw_bridge is not None
        result = await asyncio.to_thread(
            ctx.openclaw_bridge.set_tool_disabled,
            body.capability_id,
            body.disabled,
        )
        return JSONResponse(status_code=200 if result.get("ok") else 422, content=result)

    @router.post("/api/capabilities/verify", dependencies=[Depends(require_auth)])
    async def post_capability_verify(body: CapabilityVerifyRequest) -> JSONResponse:
        assert ctx.openclaw_bridge is not None
        result = await ctx.openclaw_bridge.verify_capability(body.capability_id)
        if not result.get("ok"):
            err = str(result.get("error") or "")
            code = 403 if err in {"unauthorized_openclaw_tool", "plugin_not_authorized", "tool_disabled_by_user"} else 422
            return JSONResponse(status_code=code, content=result)
        return JSONResponse(status_code=200, content=result)

    @router.post("/api/openclaw/invoke", dependencies=[Depends(require_auth)])
    async def post_openclaw_invoke(
        body: OpenClawToolInvokeRequest,
        x_aoi_correlation_id: str | None = Header(default=None),
        x_aoi_delegation_depth: str | None = Header(default=None),
    ) -> JSONResponse:
        assert ctx.openclaw_bridge is not None
        try:
            depth = int(x_aoi_delegation_depth or "0")
        except ValueError:
            depth = 0
        result = await ctx.openclaw_bridge.invoke_openclaw_tool(
            body.tool,
            body.args,
            session_key=body.session_key,
            correlation_id=x_aoi_correlation_id,
            delegation_depth=depth,
            allow_mutating=body.allow_mutating,
        )
        if not result.get("ok"):
            err = str(result.get("error") or "")
            status_code = (
                403
                if err
                in {
                    "unauthorized_openclaw_tool",
                    "plugin_not_authorized",
                    "tool_disabled_by_user",
                    "mutating_tool_requires_authorization",
                    "circular_delegation_prevented",
                }
                else 422
            )
            return JSONResponse(status_code=status_code, content=result)
        return JSONResponse(status_code=200, content=result)

    # ── Per-Device Companion Pairing & Authentication (PocketDock) ──────────

    _pairing_claim_attempts: dict[str, list[float]] = {}

    @router.post("/api/auth/pairing/start", dependencies=[Depends(require_auth)])
    async def start_device_pairing(request: Request) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        explicit_url = str(body.get("server_url") or "").strip().rstrip("/")
        if not explicit_url:
            forwarded_proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
            forwarded_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
            explicit_url = f"{forwarded_proto}://{forwarded_host}" if forwarded_host else str(request.base_url).rstrip("/")
        try:
            session = ctx.device_tokens.create_pairing_session(
                server_url=explicit_url,
                device_name=str(body.get("device_name") or ""),
                platform=str(body.get("platform") or "android"),
                ttl_seconds=int(body.get("ttl_seconds") or 300),
            )
            return {"ok": True, "pairing": session}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/auth/pairing/claim")
    async def claim_device_pairing(request: Request) -> dict[str, Any]:
        from device_auth import PairingError

        assert ctx.device_tokens is not None
        client_ip = (request.headers.get("x-forwarded-for") or (request.client.host if request.client else "unknown")).split(",")[0].strip()
        now_s = time.time()
        window = [ts for ts in _pairing_claim_attempts.get(client_ip, []) if now_s - ts < 300.0]
        if len(window) >= 12:
            raise HTTPException(status_code=429, detail="Too many pairing attempts. Wait a few minutes and try again.")
        window.append(now_s)
        _pairing_claim_attempts[client_ip] = window

        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON object")
        try:
            claimed = ctx.device_tokens.claim_pairing_session(
                pairing_code=str(body.get("pairing_code") or ""),
                device_name=str(body.get("device_name") or ""),
                device_id=str(body.get("device_id") or ""),
                platform=str(body.get("platform") or ""),
            )
            return {
                "ok": True,
                **claimed,
                "config": {
                    "server_url": claimed["server_url"],
                    "calendar_mode": "pocketdock_native",
                    "reminders_authority": "aoi",
                },
            }
        except PairingError as exc:
            raise HTTPException(status_code=exc.http_status, detail=str(exc)) from exc

    @router.get("/api/auth/devices", dependencies=[Depends(require_auth)])
    async def list_auth_devices(include_revoked: bool = Query(default=False)) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        return {"ok": True, "devices": ctx.device_tokens.list_devices(include_revoked=include_revoked)}

    @router.post("/api/auth/devices", dependencies=[Depends(require_auth)])
    async def mint_auth_device(request: Request) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        body = await request.json()
        try:
            minted = ctx.device_tokens.mint_token(
                device_name=str(body.get("device_name") or ""),
                device_id=str(body.get("device_id") or ""),
                platform=str(body.get("platform") or "android"),
            )
            return {"ok": True, "device": minted}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.patch("/api/auth/devices/{token_id}", dependencies=[Depends(require_auth)])
    async def rename_auth_device(token_id: str, request: Request) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        body = await request.json()
        try:
            updated = ctx.device_tokens.rename_device(token_id, str(body.get("device_name") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Device not found or already revoked")
        return {"ok": True, "device": updated}

    @router.post("/api/auth/devices/sync-ping", dependencies=[Depends(require_auth)])
    async def sync_ping_current_device(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        info = ctx.device_tokens.record_sync_by_bearer(authorization)
        return {"ok": True, "recorded": info is not None, "last_sync_at_ms": info.get("last_sync_at_ms") if info else None}

    @router.delete("/api/auth/devices/{token_id}", dependencies=[Depends(require_auth)])
    async def revoke_auth_device(token_id: str) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        revoked = ctx.device_tokens.revoke_by_id(token_id)
        if not revoked:
            raise HTTPException(status_code=404, detail="Device token not found or already revoked")
        return {"ok": True, "revoked": True, "id": token_id}

    @router.post("/api/auth/devices/logout", dependencies=[Depends(require_auth)])
    async def logout_current_device(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        assert ctx.device_tokens is not None
        revoked = ctx.device_tokens.revoke_by_bearer(authorization)
        return {"ok": True, "revoked": revoked}

    # ── Unified Integration Status Model ─────────────────────────────────────

    @router.get("/api/integrations/status", dependencies=[Depends(require_auth)])
    async def get_integrations_status() -> dict[str, Any]:
        # Google Calendar (strictly optional)
        google_state = "not_connected"
        google_detail = "Optional · Not connected"
        if ctx.google_workspace is not None:
            try:
                gsnap = ctx.google_workspace.list_selected_calendar_events()
                gmeta = gsnap.get("status") if isinstance(gsnap.get("status"), dict) else {}
                if bool(gmeta.get("available")):
                    google_state = "connected_verified"
                    google_detail = "Optional · Connected"
                elif gmeta.get("reauth_required"):
                    google_state = "auth_required"
                    google_detail = "Optional · Re-authentication required"
            except Exception:
                google_state = "not_connected"

        # Telegram (strictly optional delivery channel)
        tg_state = "not_connected"
        tg_detail = "Optional · Not connected"
        try:
            tg = ctx.ops_engine.get_telegram_status()
            if isinstance(tg, dict) and bool(tg.get("configured")):
                tg_state = "connected_verified" if tg.get("reachable", True) else "connected_degraded"
                tg_detail = "Optional · Connected" if tg_state == "connected_verified" else "Optional · Connected (degraded)"
        except Exception:
            tg_state = "not_connected"

        # Desktop companion device check
        desktop_state = "not_connected"
        desktop_detail = "Not currently connected"
        if ctx.device_tokens is not None:
            devs = ctx.device_tokens.list_devices(include_revoked=False)
            desktop_devs = [d for d in devs if "desktop" in str(d.get("platform") or "")]
            active_desk = [d for d in desktop_devs if d.get("connection_status") == "connected"]
            if active_desk:
                desktop_state = "connected_verified"
                desktop_detail = f"Connected ({active_desk[0]['device_name']})"
            elif desktop_devs:
                desktop_state = "not_connected"
                desktop_detail = "Paired · Not currently connected"

        return {
            "ok": True,
            "integrations": {
                "pocketdock_calendar": {
                    "name": "PocketDock Calendar",
                    "state": "native_available",
                    "label": "Active",
                    "optional": False,
                    "detail": "First-party AOI calendar active",
                },
                "aoi_connection": {
                    "name": "AOI Connection",
                    "state": "connected_verified",
                    "label": "Connected",
                    "optional": False,
                    "detail": "Canonical sync & Friday AI ready",
                },
                "reminders": {
                    "name": "AOI ReminderService",
                    "state": "native_available",
                    "label": "Active",
                    "optional": False,
                    "detail": "Canonical reminders active across connected clients",
                },
                "google_calendar": {
                    "name": "Google Calendar",
                    "state": google_state,
                    "label": google_detail,
                    "optional": True,
                    "detail": google_detail,
                },
                "telegram": {
                    "name": "Telegram",
                    "state": tg_state,
                    "label": tg_detail,
                    "optional": True,
                    "detail": tg_detail,
                },
                "desktop": {
                    "name": "Desktop",
                    "state": desktop_state,
                    "label": desktop_detail,
                    "optional": True,
                    "detail": desktop_detail,
                },
            },
        }

    return router
