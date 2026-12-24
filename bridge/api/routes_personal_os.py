"""Domain APIRouter module: routes_personal_os."""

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
    router = APIRouter(dependencies=[Depends(ctx.require_access)])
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
    google_workspace = ctx.google_workspace
    require_auth = ctx.require_auth
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/os/world-state")
    async def get_os_world_state(
        refresh: bool = Query(default=False),
        domain: str | None = Query(default=None),
    ) -> dict[str, Any]:
        if refresh:
            await asyncio.to_thread(
                personal_os.refresh_world_state_from_sources,
                store=store,
                ops_engine=ops_engine,
                compute_mesh=compute_mesh,
                intel_engine=intel_engine,
            )
        return personal_os.get_world_state(domain=domain)

    @router.post("/api/os/world-state", dependencies=[Depends(require_auth)])
    async def post_os_world_state(body: dict[str, Any]) -> dict[str, Any]:
        try:
            entry = personal_os.update_world_state(
                domain=str(body.get("domain", "personal")),
                key=str(body.get("key", "note")),
                value=body.get("value"),
                source=str(body.get("source", "api")),
                ttl_minutes=int(body.get("ttl_minutes", 120)),
                confidence=float(body.get("confidence", 1.0)),
                state_kind=str(body.get("state_kind", "confirmed")),
            )
            return {"ok": True, "entry": entry}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/os/projects")
    async def get_os_projects() -> dict[str, Any]:
        return {"ok": True, "projects": personal_os.list_projects()}

    @router.post("/api/os/projects", dependencies=[Depends(require_auth)])
    async def post_os_project(body: dict[str, Any]) -> dict[str, Any]:
        name = str(body.get("name", "")).strip()
        if not name:
            raise HTTPException(status_code=422, detail="Project name is required")
        proj = personal_os.upsert_project(
            project_id=body.get("project_id"),
            name=name,
            repo_path=str(body.get("repo_path", "")),
            branch=str(body.get("branch", "")),
            summary=str(body.get("summary", "")),
            status=str(body.get("status", "active")),
            next_actions=body.get("next_actions"),
            category=body.get("category"),
            target_date=body.get("target_date"),
            milestones=body.get("milestones"),
            notes=body.get("notes"),
            linked_doc_refs=body.get("linked_doc_refs"),
            progress_pct=body.get("progress_pct"),
        )
        return {"ok": True, "project": proj}

    @router.delete("/api/os/projects/{project_id}", dependencies=[Depends(require_auth)])
    async def delete_os_project(project_id: str) -> dict[str, Any]:
        if not personal_os.delete_project(project_id):
            raise HTTPException(status_code=404, detail=f"Project '{project_id}' not found")
        return {"ok": True, "deleted": True, "id": project_id}

    @router.delete("/api/os/goals/{goal_id}", dependencies=[Depends(require_auth)])
    async def delete_os_goal(goal_id: str) -> dict[str, Any]:
        if not personal_os.delete_goal(goal_id):
            raise HTTPException(status_code=404, detail=f"Goal '{goal_id}' not found")
        return {"ok": True, "deleted": True, "id": goal_id}

    @router.post("/api/os/projects/{project_id}/decisions", dependencies=[Depends(require_auth)])
    async def post_os_project_decision(project_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            proj = personal_os.record_project_decision(
                project_id,
                decision=str(body.get("decision", "")),
                rationale=str(body.get("rationale", "")),
            )
            return {"ok": True, "project": proj}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/os/projects/{project_id}/handoff", dependencies=[Depends(require_auth)])
    async def post_os_project_handoff(project_id: str) -> dict[str, Any]:
        try:
            handoff = personal_os.generate_project_handoff(project_id, active_tasks=ops_engine.list_pocketdock_tasks())
            return {"ok": True, "handoff": handoff}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/os/goals")
    async def get_os_goals(status: str | None = Query(default=None)) -> dict[str, Any]:
        return {"ok": True, "goals": personal_os.list_goals(status=status)}

    @router.post("/api/os/goals", dependencies=[Depends(require_auth)])
    async def post_os_goal(body: dict[str, Any]) -> dict[str, Any]:
        title = str(body.get("title", "")).strip()
        if not title:
            raise HTTPException(status_code=422, detail="Goal title is required")
        goal = personal_os.upsert_goal(
            goal_id=body.get("goal_id"),
            title=title,
            domain=str(body.get("domain", "personal")),
            priority=int(body.get("priority", 3)),
            status=str(body.get("status", "active")),
            progress_pct=int(body.get("progress_pct", 0)),
            linked_project_id=str(body.get("linked_project_id", "")),
            linked_task_ids=body.get("linked_task_ids"),
            research_topics=body.get("research_topics"),
            due_at=str(body.get("due_at", "")),
            source=str(body.get("source", "user")),
            notes=str(body.get("notes", "")),
        )
        return {"ok": True, "goal": goal}

    @router.get("/api/os/proactive")
    async def get_os_proactive(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "notifications": personal_os.list_proactive_notifications(limit=limit)}

    @router.post("/api/os/proactive/evaluate", dependencies=[Depends(require_auth)])
    async def post_os_proactive_evaluate() -> dict[str, Any]:
        return personal_os.evaluate_proactive_triggers(ops_engine=ops_engine, store=store)

    @router.post("/api/os/proactive/{notification_id}/feedback", dependencies=[Depends(require_auth)])
    async def post_os_proactive_feedback(notification_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.submit_proactive_feedback(notification_id, str(body.get("feedback", "")))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/os/automations")
    async def get_os_automations() -> dict[str, Any]:
        return {
            "ok": True,
            "rules": personal_os.list_automation_rules(),
            "audit": personal_os.get_automation_audit(limit=30),
        }

    @router.post("/api/os/automations/rules", dependencies=[Depends(require_auth)])
    async def post_os_automation_rule(body: dict[str, Any]) -> dict[str, Any]:
        try:
            rule = personal_os.upsert_automation_rule(
                rule_id=body.get("rule_id"),
                name=str(body.get("name", "Untitled Rule")),
                event_type=str(body.get("event_type", "manual")),
                conditions=body.get("conditions"),
                action_type=str(body.get("action_type", "")),
                action_payload=body.get("action_payload"),
                enabled=bool(body.get("enabled", True)),
                cooldown_seconds=int(body.get("cooldown_seconds", 300)),
                max_runs_per_hour=int(body.get("max_runs_per_hour", 6)),
            )
            return {"ok": True, "rule": rule}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/automations/events", dependencies=[Depends(require_auth)])
    async def post_os_automation_event(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.evaluate_automation_event(
            event_type=str(body.get("event_type", "")),
            payload=body.get("payload"),
            idempotency_key=str(body.get("idempotency_key", "")),
            dry_run=bool(body.get("dry_run", False)),
            ops_engine=ops_engine,
            store=store,
        )

    @router.get("/api/os/workflows")
    async def get_os_workflows() -> dict[str, Any]:
        return {"ok": True, "workflows": personal_os.list_workflow_candidates()}

    @router.post("/api/os/workflows/patterns", dependencies=[Depends(require_auth)])
    async def post_os_workflow_pattern(body: dict[str, Any]) -> dict[str, Any]:
        wf = personal_os.record_task_pattern(
            title=str(body.get("title", "")),
            steps=list(body.get("steps") or []),
            description=str(body.get("description", "")),
        )
        return {"ok": True, "workflow": wf}

    @router.post("/api/os/workflows/{workflow_id}/review", dependencies=[Depends(require_auth)])
    async def post_os_workflow_review(workflow_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            wf = personal_os.review_workflow_candidate(workflow_id, str(body.get("decision", "")))
            return {"ok": True, "workflow": wf}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/os/inbox")
    async def get_os_inbox(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
        return {"ok": True, "items": personal_os.list_content_inbox_items(limit=limit)}

    @router.post("/api/os/inbox/capture", dependencies=[Depends(require_auth)])
    async def post_os_inbox_capture(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.capture_content_item(
                content=str(body.get("content", "")),
                source_channel=str(body.get("source_channel", "web")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/inbox/{item_id}/resolve", dependencies=[Depends(require_auth)])
    async def post_os_inbox_resolve(item_id: str) -> dict[str, Any]:
        item = personal_os.get_inbox_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Inbox item not found")
        source_url = str((item.get("metadata") or {}).get("original_source_url") or "")
        if not source_url:
            raise HTTPException(status_code=422, detail="This item has no public URL to resolve")
        from media_engine import resolve_shared_content_url

        resolution = await resolve_shared_content_url(source_url, web_intel=web_intel)
        updated = personal_os.update_content_resolution(item_id, resolution)
        return {"ok": bool(resolution.get("ok")), "item": updated, "resolution": resolution}

    @router.post("/api/os/inbox/{item_id}/decision", dependencies=[Depends(require_auth)])
    async def post_os_inbox_decision(item_id: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.decide_content_item(
                item_id,
                action=str(body.get("action", "")),
                ops_engine=ops_engine,
                second_brain=second_brain,
                project_id=str(body.get("project_id", "")),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/inbox", dependencies=[Depends(require_auth)])
    async def post_os_inbox(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return personal_os.ingest_inbox_item(
                content=str(body.get("content", "")),
                kind=str(body.get("kind", "auto")),
                source_channel=str(body.get("source_channel", "web")),
                ops_engine=ops_engine,
                second_brain=second_brain,
                learning_engine=learning_engine,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/os/dossiers")
    async def get_os_dossiers(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "dossiers": personal_os.list_research_dossiers(limit=limit)}

    @router.post("/api/os/dossiers", dependencies=[Depends(require_auth)])
    async def post_os_dossier(body: dict[str, Any]) -> dict[str, Any]:
        topic = str(body.get("topic", "")).strip()
        if not topic:
            raise HTTPException(status_code=422, detail="Topic is required")
        dossier = personal_os.create_research_dossier(
            topic=topic,
            goal_id=str(body.get("goal_id", "")),
            summary=str(body.get("summary", "")),
            intel_engine=intel_engine,
            second_brain=second_brain,
        )
        return {"ok": True, "dossier": dossier}

    @router.post("/api/os/study-pack", dependencies=[Depends(require_auth)])
    async def post_os_study_pack(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.generate_study_pack(
            topic=str(body.get("topic", "")),
            mode=str(body.get("mode", "quiz")),
            second_brain=second_brain,
        )

    @router.post("/api/os/ambient", dependencies=[Depends(require_auth)])
    async def post_os_ambient(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.set_ambient_context(
            session_id=str(body.get("session_id", "web-session")),
            device_label=str(body.get("device_label", "web-client")),
            opted_in=bool(body.get("opted_in", False)),
            context=body.get("context"),
            ttl_minutes=int(body.get("ttl_minutes", 60)),
        )

    @router.get("/api/os/timeline")
    async def get_os_timeline(
        limit: int = Query(default=40, ge=1, le=150),
        domain: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {"ok": True, "events": personal_os.get_timeline(limit=limit, domain=domain)}

    @router.get("/api/os/capabilities")
    async def get_os_capabilities() -> dict[str, Any]:
        return personal_os.get_capability_registry(
            vector_engine=vector_engine,
            compute_mesh=compute_mesh,
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            learning_engine=learning_engine,
            google_workspace=getattr(ctx, "google_workspace", None),
            openclaw_bridge=getattr(ctx, "openclaw_bridge", None),
        )

    @router.post("/api/os/preview-action", dependencies=[Depends(require_auth)])
    async def post_os_preview_action(body: dict[str, Any]) -> dict[str, Any]:
        return personal_os.preview_action(
            action_type=str(body.get("action_type", "")),
            target=str(body.get("target", "")),
            params=body.get("params"),
        )

    @router.post("/api/os/route", dependencies=[Depends(require_auth)])
    async def post_os_route(body: dict[str, Any]) -> dict[str, Any]:
        from friday_chat import route_intelligence_request

        return {
            "ok": True,
            "route": route_intelligence_request(
                str(body.get("message", "")),
                has_attachments=bool(body.get("has_attachments", False)),
                council_requested=bool(body.get("council_requested", False)),
            ),
        }

    @router.post("/api/os/backup/create", dependencies=[Depends(require_auth)])
    async def post_os_backup_create(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import create_cognitive_backup

        passphrase = str(body.get("passphrase", ""))
        try:
            return await asyncio.to_thread(create_cognitive_backup, resolved_workspace, passphrase)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/backup/verify", dependencies=[Depends(require_auth)])
    async def post_os_backup_verify(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import verify_cognitive_backup

        try:
            return await asyncio.to_thread(
                verify_cognitive_backup,
                Path(str(body.get("path", ""))),
                str(body.get("passphrase", "")),
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/backup/restore", dependencies=[Depends(require_auth)])
    async def post_os_backup_restore(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_backup import restore_cognitive_backup

        target = Path(str(body.get("target_workspace") or resolved_workspace))
        try:
            return await asyncio.to_thread(
                restore_cognitive_backup,
                Path(str(body.get("path", ""))),
                str(body.get("passphrase", "")),
                target,
                dry_run=bool(body.get("dry_run", True)),
            )
        except Exception as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/proactive/deliver-telegram", dependencies=[Depends(require_auth)])
    async def post_os_proactive_deliver_telegram(limit: int = Query(default=3, ge=1, le=10)) -> dict[str, Any]:
        return await personal_os.deliver_proactive_to_telegram(ops_engine, limit=limit)

    @router.post("/api/os/projects/{project_id}/sync-repo", dependencies=[Depends(require_auth)])
    async def post_os_project_sync_repo(project_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(personal_os.sync_repo_project_context, project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/os/goals/research", dependencies=[Depends(require_auth)])
    async def post_os_goals_research() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.run_autonomous_goal_research,
            intel_engine=intel_engine,
            second_brain=second_brain,
        )

    @router.get("/api/os/tasks/sessions")
    async def get_os_task_sessions(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"ok": True, "sessions": personal_os.list_task_sessions(limit=limit)}

    @router.post("/api/os/tasks/sessions", dependencies=[Depends(require_auth)])
    async def post_os_task_session(body: dict[str, Any]) -> dict[str, Any]:
        try:
            sess = personal_os.create_task_session(
                title=str(body.get("title", "Resumable Task")),
                steps=list(body.get("steps") or []),
                max_retries=int(body.get("max_retries", 2)),
                timeout_seconds=int(body.get("timeout_seconds", 30)),
            )
            return {"ok": True, "session": sess}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/tasks/sessions/{session_id}/resume", dependencies=[Depends(require_auth)])
    async def post_os_task_session_resume(
        session_id: str,
        max_steps: int | None = Query(default=None, ge=1, le=20),
    ) -> dict[str, Any]:
        try:
            sess = personal_os.resume_task_session(
                session_id,
                ops_engine=ops_engine,
                store=store,
                max_steps=max_steps,
            )
            return {"ok": True, "session": sess}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/os/tasks/sessions/{session_id}/cancel", dependencies=[Depends(require_auth)])
    async def post_os_task_session_cancel(session_id: str) -> dict[str, Any]:
        try:
            return {"ok": True, "session": personal_os.cancel_task_session(session_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/os/search")
    async def get_os_unified_search(
        q: str = Query(..., min_length=1, max_length=240),
        limit: int = Query(default=12, ge=1, le=30),
        mode: str = Query(default="hybrid", pattern="^(exact|hybrid|semantic)$"),
        sources: str | None = Query(default=None, max_length=200),
        include_gmail: bool = Query(default=False),
    ) -> dict[str, Any]:
        source_types = [part.strip().lower() for part in (sources or "").split(",") if part.strip()]
        artifact_service = None
        if not source_types or "artifact" in source_types:
            try:
                artifact_service = _get_artifact_service()
            except Exception:
                artifact_service = None
        result = await asyncio.to_thread(
            personal_os.unified_search,
            q,
            learning_engine=learning_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            vector_engine=vector_engine,
            ops_engine=ops_engine,
            google_workspace=google_workspace,
            proactive_engine=proactive_engine,
            web_intel=web_intel,
            artifact_service=artifact_service,
            limit=limit,
            mode=mode,
            source_types=source_types,
        )
        if include_gmail and google_workspace is not None:
            try:
                accounts_payload = await asyncio.to_thread(google_workspace.list_accounts)
                accounts = [
                    account for account in accounts_payload.get("accounts", [])
                    if account.get("connected") and account.get("gmail_access")
                ]
                searches = await asyncio.gather(*[
                    google_workspace.search_gmail_messages(
                        str(account["account_key"]), query=q, limit=min(5, limit)
                    )
                    for account in accounts
                ], return_exceptions=True)
                for search in searches:
                    if isinstance(search, Exception) or not isinstance(search, dict) or not search.get("ok"):
                        continue
                    for message in search.get("messages", []):
                        result.setdefault("hits", []).append({
                            "key": f"gmail:{search.get('account_key')}:{message.get('id')}",
                            "source_type": "google_gmail",
                            "title": str(message.get("subject") or "(No subject)")[:140],
                            "snippet": str(message.get("snippet") or message.get("from") or "")[:260],
                            "trust_level": "untrusted_private_document",
                            "observed_at": str(message.get("date") or ""),
                            "score": 1.0,
                            "account_key": str(search.get("account_key") or ""),
                            "url": str(message.get("url") or ""),
                        })
                if source_types:
                    result["hits"] = [
                        hit for hit in result.get("hits", [])
                        if str(hit.get("source_type", "")).lower() in source_types
                    ]
                result["hits"] = result.get("hits", [])[:limit]
                result["count"] = len(result["hits"])
            except Exception:
                pass
        result["gmail_searched"] = bool(include_gmail)
        return result

    @router.get("/api/os/health")
    async def get_os_health() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.get_integration_health,
            vector_engine=vector_engine,
            ops_engine=ops_engine,
            compute_mesh=compute_mesh,
        )

    @router.get("/api/os/briefing", dependencies=[Depends(require_auth)])
    async def get_os_briefing() -> dict[str, Any]:
        return await asyncio.to_thread(
            personal_os.generate_daily_briefing,
            ops_engine=ops_engine,
            learning_engine=learning_engine,
            intel_engine=intel_engine,
            store=store,
        )

    # --- Intent Continuity, Open Loops, Outcomes, Dependencies, Rehydration ---

    @router.get("/api/os/intentions", dependencies=[Depends(require_auth)])
    async def get_os_intentions(
        status: str | None = Query(default=None),
        project_id: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "intentions": personal_os.list_intentions(status=status, project_id=project_id, limit=limit),
        }

    @router.post("/api/os/intentions", dependencies=[Depends(require_auth)])
    async def post_os_intention(body: dict[str, Any]) -> dict[str, Any]:
        try:
            item = personal_os.upsert_intention(
                objective=str(body.get("objective") or ""),
                intention_id=body.get("intention_id"),
                status=str(body.get("status") or "exploring"),
                project_id=str(body.get("project_id") or ""),
                entities=list(body.get("entities") or []),
                conversation_id=body.get("conversation_id"),
                requirements=list(body.get("requirements") or []),
                constraints=list(body.get("constraints") or []),
                unresolved_questions=body.get("unresolved_questions"),
                decisions=body.get("decisions"),
                evidence=body.get("evidence"),
                review_conditions=str(body.get("review_conditions") or ""),
                completion_criteria=str(body.get("completion_criteria") or ""),
                confidence=float(body.get("confidence", 0.72)),
            )
            return {"ok": True, "intention": item}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/intentions/{intention_id}/reassess", dependencies=[Depends(require_auth)])
    async def post_os_intention_reassess(intention_id: str, body: dict[str, Any]) -> dict[str, Any]:
        updated = personal_os.reassess_intention(
            intention_id,
            new_evidence=str(body.get("new_evidence") or ""),
            changed_circumstances=str(body.get("changed_circumstances") or ""),
            suggest_reconsideration=bool(body.get("suggest_reconsideration", True)),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Intention not found.")
        return {"ok": True, "intention": updated}

    @router.get("/api/os/open-loops", dependencies=[Depends(require_auth)])
    async def get_os_open_loops(
        status: str | None = Query(default="open"),
        intention_id: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "open_loops": personal_os.list_open_loops(status=status, intention_id=intention_id, limit=limit),
        }

    @router.post("/api/os/open-loops", dependencies=[Depends(require_auth)])
    async def post_os_open_loop(body: dict[str, Any]) -> dict[str, Any]:
        try:
            loop = personal_os.upsert_open_loop(
                title=str(body.get("title") or ""),
                loop_id=body.get("loop_id"),
                loop_type=str(body.get("loop_type") or "question"),
                intention_id=str(body.get("intention_id") or ""),
                project_id=str(body.get("project_id") or ""),
                conversation_id=str(body.get("conversation_id") or ""),
                source_ref=str(body.get("source_ref") or ""),
                pending_dependency=str(body.get("pending_dependency") or ""),
                follow_up_condition=str(body.get("follow_up_condition") or ""),
            )
            return {"ok": True, "open_loop": loop}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/os/open-loops/{loop_id}/resolve", dependencies=[Depends(require_auth)])
    async def post_os_open_loop_resolve(loop_id: str, body: dict[str, Any]) -> dict[str, Any]:
        updated = personal_os.resolve_open_loop(
            loop_id,
            status=str(body.get("status") or "resolved"),
            note=str(body.get("note") or ""),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Open loop not found.")
        return {"ok": True, "open_loop": updated}

    @router.get("/api/os/outcomes", dependencies=[Depends(require_auth)])
    async def get_os_outcomes(
        ref_type: str | None = Query(default=None),
        outcome_status: str | None = Query(default=None),
        limit: int = Query(default=30, ge=1, le=100),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "outcomes": personal_os.list_outcomes(ref_type=ref_type, outcome_status=outcome_status, limit=limit),
        }

    @router.post("/api/os/outcomes", dependencies=[Depends(require_auth)])
    async def post_os_outcome(body: dict[str, Any]) -> dict[str, Any]:
        record = personal_os.record_outcome(
            ref_type=str(body.get("ref_type") or "task_session"),
            ref_id=str(body.get("ref_id") or ""),
            objective=str(body.get("objective") or ""),
            success_criteria=str(body.get("success_criteria") or ""),
            execution_status=str(body.get("execution_status") or "succeeded"),
            outcome_status=str(body.get("outcome_status") or "awaiting_feedback"),
            actions=list(body.get("actions") or []),
            evidence=list(body.get("evidence") or []),
        )
        return {"ok": True, "outcome": record}

    @router.post("/api/os/outcomes/{outcome_id}/feedback", dependencies=[Depends(require_auth)])
    async def post_os_outcome_feedback(outcome_id: str, body: dict[str, Any]) -> dict[str, Any]:
        updated = personal_os.update_outcome_feedback(
            outcome_id,
            outcome_status=str(body.get("outcome_status") or "awaiting_feedback"),
            user_feedback=str(body.get("user_feedback") or ""),
            evidence=list(body.get("evidence") or []),
            lesson_learned=str(body.get("lesson_learned") or ""),
            learning_engine=learning_engine,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Outcome record not found.")
        return {"ok": True, "outcome": updated}

    @router.get("/api/os/dependencies", dependencies=[Depends(require_auth)])
    async def get_os_dependencies(
        subject_id: str | None = Query(default=None),
        status: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "dependencies": personal_os.list_dependencies(subject_id=subject_id, status=status),
        }

    @router.post("/api/os/dependencies", dependencies=[Depends(require_auth)])
    async def post_os_dependency(body: dict[str, Any]) -> dict[str, Any]:
        dep = personal_os.upsert_dependency(
            subject_type=str(body.get("subject_type") or "task"),
            subject_id=str(body.get("subject_id") or ""),
            depends_on_type=str(body.get("depends_on_type") or "task"),
            depends_on_id=str(body.get("depends_on_id") or ""),
            status=str(body.get("status") or "waiting_dependency"),
            reason=str(body.get("reason") or ""),
        )
        return {"ok": True, "dependency": dep}

    @router.post("/api/os/dossiers/{dossier_id}/evolve", dependencies=[Depends(require_auth)])
    async def post_os_dossier_evolve(dossier_id: str, body: dict[str, Any]) -> dict[str, Any]:
        updated = personal_os.evolve_research_dossier(
            dossier_id,
            finding=str(body.get("finding") or ""),
            source_url=str(body.get("source_url") or ""),
            classification=str(body.get("classification") or "new_info"),
            revised_conclusion=str(body.get("revised_conclusion") or ""),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Research dossier not found.")
        return {"ok": True, "dossier": updated}

    @router.post("/api/os/rehydrate", dependencies=[Depends(require_auth)])
    async def post_os_rehydrate(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_continuity import classify_user_command, resolve_personal_vocabulary, select_research_depth

        q = str(body.get("query") or "")
        cmd = classify_user_command(q)
        vocab = resolve_personal_vocabulary(q)
        depth = select_research_depth(q, cmd["command_kind"])
        ctx_bundle = personal_os.rehydrate_context(
            q,
            conversation_id=body.get("conversation_id"),
            project_id=body.get("project_id"),
        )
        return {
            "ok": True,
            "command": cmd,
            "vocabulary": vocab,
            "research_depth": depth,
            "rehydration": ctx_bundle,
        }

    @router.post("/api/os/counterfactual", dependencies=[Depends(require_auth)])
    async def post_os_counterfactual(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_continuity import evaluate_counterfactual

        result = evaluate_counterfactual(
            str(body.get("scenario_type") or ""),
            dict(body.get("params") or {}),
        )
        return {"ok": True, "result": result}

    @router.post("/api/os/semantic-diff", dependencies=[Depends(require_auth)])
    async def post_os_semantic_diff(body: dict[str, Any]) -> dict[str, Any]:
        from cognitive_continuity import compute_semantic_diff

        diff = compute_semantic_diff(
            str(body.get("old_text") or ""),
            str(body.get("new_text") or ""),
            old_meta=body.get("old_meta"),
            new_meta=body.get("new_meta"),
        )
        return {"ok": True, "diff": diff}

    _upos_singleton: list[Any] = []

    def _get_unified_pos() -> Any:
        if _upos_singleton:
            return _upos_singleton[0]
        from pocketdock_repository import PocketDockRepository
        from unified_pos import UnifiedPersonalOS

        repo = PocketDockRepository(
            base_url=resolved_pd_url,
            api_key=resolved_pd_key,
            store=store,
            ops_engine=ops_engine,
            live_mode=resolved_live,
        )
        inst = UnifiedPersonalOS(
            pocketdock_repository=repo,
            personal_os=personal_os,
            second_brain=second_brain,
            ops_engine=ops_engine,
        )
        if ctx.reminder_service is not None:
            inst.reminders = ctx.reminder_service
            inst.scheduler = ctx.reminder_service.scheduler
        _upos_singleton.append(inst)
        return inst

    @router.post("/api/os/nl", dependencies=[Depends(require_auth)])
    async def post_os_natural_language(body: dict[str, Any]) -> dict[str, Any]:
        upos = _get_unified_pos()
        return await upos.execute_natural_language(
            str(body.get("text") or ""),
            thread_id=str(body.get("thread_id") or "").strip() or None,
            client_surface=str(body.get("client_surface") or "aoi_web").strip() or "aoi_web",
            confirmation_token=str(body.get("confirmation_token") or "").strip() or None,
            confirmed=bool(body.get("confirmed", False)),
        )

    @router.post("/api/os/crud", dependencies=[Depends(require_auth)])
    async def post_os_unified_crud(body: dict[str, Any]) -> dict[str, Any]:
        upos = _get_unified_pos()
        return await upos.execute_crud(
            entity=str(body.get("entity") or ""),
            action=str(body.get("action") or ""),
            data=body.get("data") if isinstance(body.get("data"), dict) else {},
            entity_id=str(body.get("entity_id") or "").strip() or None,
            confirmation_token=str(body.get("confirmation_token") or "").strip() or None,
            confirmed=bool(body.get("confirmed", False)),
            surface=str(body.get("client_surface") or "aoi_web").strip() or "aoi_web",
            thread_id=str(body.get("thread_id") or "").strip() or None,
        )

    @router.post("/api/os/confirm", dependencies=[Depends(require_auth)])
    async def post_os_confirm_token(body: dict[str, Any]) -> dict[str, Any]:
        upos = _get_unified_pos()
        tok = str(body.get("confirmation_token") or "").strip()
        if not tok:
            raise HTTPException(status_code=422, detail="confirmation_token is required")
        return await upos.execute_confirmed_token(
            tok,
            surface=str(body.get("client_surface") or "aoi_web").strip() or "aoi_web",
            thread_id=str(body.get("thread_id") or "").strip() or None,
        )

    @router.get("/api/os/audit", dependencies=[Depends(require_auth)])
    async def get_os_audit(limit: int = Query(default=30, ge=1, le=200)) -> dict[str, Any]:
        upos = _get_unified_pos()
        return {"ok": True, "entries": upos.get_audit_log(limit=limit)}

    @router.post("/api/os/channel", dependencies=[Depends(require_auth)])
    async def post_os_channel_request(body: dict[str, Any]) -> dict[str, Any]:
        upos = _get_unified_pos()
        return await upos.handle_channel_request(
            str(body.get("text") or ""),
            channel=str(body.get("channel") or "aoi_web").strip() or "aoi_web",
            thread_id=str(body.get("thread_id") or "").strip() or None,
            owner_id="owner",  # Derived from authenticated session/Bearer token, never spoofable
            is_group=bool(body.get("is_group", False)),
            confirmation_token=str(body.get("confirmation_token") or "").strip() or None,
            source_message_id=str(body.get("source_message_id") or "").strip() or None,
            shadow_eval=bool(body.get("shadow_eval", False)),
        )

    @router.get("/api/os/scheduler/health", dependencies=[Depends(require_auth)])
    async def get_os_scheduler_health() -> dict[str, Any]:
        upos = _get_unified_pos()
        if upos.scheduler is None:
            return {"ok": False, "error": "scheduler_unavailable"}
        return upos.scheduler.get_health()

    @router.get("/api/os/eval/summary", dependencies=[Depends(require_auth)])
    async def get_os_eval_summary() -> dict[str, Any]:
        upos = _get_unified_pos()
        bench = upos.evaluator.run_benchmark_suite()
        signals = upos.evaluator.list_signals(limit=20)
        return {"ok": True, "benchmark": bench, "recent_signal_count": len(signals)}

    @router.get("/api/os/briefing/personal", dependencies=[Depends(require_auth)])
    async def get_os_personal_briefing() -> dict[str, Any]:
        upos = _get_unified_pos()
        return await upos.build_personal_briefing()

    return router
