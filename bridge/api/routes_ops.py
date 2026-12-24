"""Domain APIRouter module: routes_ops."""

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
from pocketdock_repository import PocketDockRepository
from proactive_engine import CalendarRevisionConflict
from runtime_resources import ResourceAdmissionDenied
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
    require_auth = ctx.require_auth
    require_privileged = ctx.require_privileged
    require_private_artifact_auth = ctx.require_private_artifact_auth
    _pd_headers = ctx.pd_headers
    _check_pocketdock_reachable = ctx.check_pocketdock_reachable
    _get_artifact_service = ctx.get_artifact_service
    _artifact_error = ctx.artifact_error
    _artifact_file = ctx.artifact_file

    @router.get("/api/ops/preferences")
    async def get_ops_preferences() -> dict[str, Any]:
        prefs = ops_engine.get_aoi_preferences()
        status = await get_chat_status(
            store=store,
            override_model=prefs.get("ai_model") or None,
        )
        oc = (status.get("engines") or {}).get("openclaw_gateway") or {}
        return {
            "ok": True,
            "preferences": prefs,
            "sync": {
                "openclaw_reachable": bool(oc.get("available")),
                "openclaw_url": str(oc.get("url") or ""),
                "active_engine": str(status.get("active_engine") or "snapshot"),
                "active_model": str(status.get("active_model") or "friday-local-brain"),
            },
        }

    @router.put("/api/ops/preferences", dependencies=[Depends(require_auth)])
    async def put_ops_preferences(body: AoiPreferencesUpdateRequest) -> dict[str, Any]:
        prefs = ops_engine.update_aoi_preferences(body.model_dump(exclude_none=True))
        status = await get_chat_status(
            store=store,
            override_model=prefs.get("ai_model") or None,
        )
        oc = (status.get("engines") or {}).get("openclaw_gateway") or {}
        return {
            "ok": True,
            "preferences": prefs,
            "sync": {
                "openclaw_reachable": bool(oc.get("available")),
                "openclaw_url": str(oc.get("url") or ""),
                "active_engine": str(status.get("active_engine") or "snapshot"),
                "active_model": str(status.get("active_model") or "friday-local-brain"),
            },
        }

    @router.get("/api/ops/drops")
    async def get_ops_drops(limit: int | None = Query(default=None, ge=1)) -> dict[str, Any]:
        return {"ok": True, "drops": ops_engine.list_drops(limit=limit)}

    @router.post("/api/ops/drops", dependencies=[Depends(require_auth)])
    async def post_ops_drop(body: QuickDropCreateRequest) -> dict[str, Any]:
        try:
            drop = ops_engine.create_drop(
                content=body.content,
                title=body.title,
                kind=body.kind,
                source_device=body.source_device,
                file_name=body.file_name,
                mime_type=body.mime_type,
                data_base64=body.data_base64,
                second_brain=second_brain,
                pin_to_brain=body.pin_to_brain,
            )
            return {"ok": True, "drop": drop}
        except ResourceAdmissionDenied as exc:
            return JSONResponse(status_code=503, content={"ok": False, "detail": exc.as_dict()})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/ops/drops/{drop_id}/to-brain", dependencies=[Depends(require_auth)])
    async def post_ops_drop_to_brain(drop_id: str) -> dict[str, Any]:
        try:
            return ops_engine.pin_drop_to_brain(drop_id, second_brain)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.delete("/api/ops/drops/{drop_id}", dependencies=[Depends(require_auth)])
    async def delete_ops_drop(drop_id: str) -> dict[str, Any]:
        removed = ops_engine.delete_drop(drop_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Drop not found")
        return {"ok": True, "removed": True}

    @router.get("/api/ops/kulon", dependencies=[Depends(require_auth)])
    async def get_ops_kulon() -> dict[str, Any]:
        return ops_engine.get_kulon_studio(campus_cache=store.get_campus())

    @router.get("/api/ops/campus/briefing", dependencies=[Depends(require_auth)])
    async def get_ops_campus_briefing(
        q: str = Query(default="", max_length=160),
    ) -> dict[str, Any]:
        from campus_engine import build_campus_briefing

        return build_campus_briefing(store.get_campus(), query=q)

    @router.post("/api/ops/kulon/drafts", dependencies=[Depends(require_auth)])
    async def post_ops_kulon_draft(body: KulonDraftSaveRequest) -> dict[str, Any]:
        try:
            return ops_engine.save_kulon_draft(
                filename=body.filename,
                course=body.course,
                title=body.title,
                message=body.message,
                lecturer=body.lecturer,
                prompt=body.prompt,
                subject=body.subject,
                url=body.url,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/ops/kulon/drafts/{filename}", dependencies=[Depends(require_auth)])
    async def delete_ops_kulon_draft(filename: str) -> dict[str, Any]:
        removed = ops_engine.delete_kulon_draft(filename)
        if not removed:
            raise HTTPException(status_code=404, detail="Draft not found")
        return {"ok": True, "removed": True}

    @router.get("/api/ops/commute")
    async def get_ops_commute(force: bool = Query(default=False)) -> dict[str, Any]:
        return await ops_engine.get_commute_radar(force=force)

    @router.get("/api/ops/telegram/status")
    async def get_ops_telegram_status() -> dict[str, Any]:
        return ops_engine.get_telegram_status()

    @router.post("/api/ops/telegram/send", dependencies=[Depends(require_privileged)])
    async def post_ops_telegram_send(body: TelegramSendRequest) -> dict[str, Any]:
        kind = (body.kind or "custom").strip().lower()
        text = (body.text or "").strip()
        if not text:
            if kind == "morning_brief":
                campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
                brief = intel_engine.generate_morning_brief(campus_data=campus, force=False)
                commute = await ops_engine.get_commute_radar(force=False)
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                text = ops_engine.format_telegram_brief(
                    morning_brief=brief,
                    commute=commute,
                    kulon=kulon,
                )
            elif kind == "bom":
                targets = intel_engine.refresh_hardware_targets()
                total_best = sum(
                    int(t.get("last_price_idr") or t.get("lowest_price_idr") or 0)
                    for t in targets
                )
                total_target = sum(int(t.get("target_price_idr") or 0) for t in targets)
                text = ops_engine.format_telegram_brief(
                    bom_summary={
                        "total_best_idr": total_best,
                        "target_budget_idr": total_target,
                        "items": targets,
                    }
                )
            elif kind == "kulon":
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                text = ops_engine.format_telegram_brief(kulon=kulon)
            else:
                raise HTTPException(status_code=422, detail="Message text is required for custom Telegram send")
        return await ops_engine.send_telegram_message(text, kind=kind, intel_engine=intel_engine)

    @router.post("/api/ops/telegram/sync-inbound", dependencies=[Depends(require_auth)])
    async def post_ops_telegram_sync_inbound() -> dict[str, Any]:
        return await ops_engine.sync_telegram_inbound(
            second_brain=second_brain,
            intel_engine=intel_engine,
        )

    @router.get("/api/ops/automations")
    async def get_ops_automations() -> dict[str, Any]:
        snap = intel_engine.get_status_snapshot()
        prog = snap.get("progress") if isinstance(snap.get("progress"), dict) else {}
        intel_auto = bool(
            prog.get("auto_scheduler")
            or snap.get("auto_scheduler")
            or snap.get("auto_scheduler_enabled")
        )
        return ops_engine.get_automations_overview(intel_auto_enabled=intel_auto)

    @router.get("/api/ops/workers", dependencies=[Depends(require_auth)])
    async def get_ops_workers() -> dict[str, Any]:
        payload = ops_engine.get_worker_activity(
            intel_engine=intel_engine,
            web_intel=web_intel,
        )
        mesh = await asyncio.to_thread(compute_mesh.get_status)
        campus_jobs = [job for job in mesh["recent_jobs"] if job["job_type"] == "kulon_sync"]
        if campus_jobs:
            latest = campus_jobs[0]
            last_success = next((job["updated_at"] for job in campus_jobs if job["status"] == "completed"), None)
            stage = latest["status"]
            status = {"queued": "queued", "leased": "running", "completed": "completed",
                      "dead_letter": "failed", "cancelled": "cancelled"}.get(stage, "unknown")
            payload["workers"].append({
                "id": "mesh_kulon_sync", "name": "KULON Sync", "purpose": "Refresh campus data using a paired device",
                "status": status, "stage": stage,
                "activity": latest["error"] or f"Attempts: {latest['attempts']}",
                "last_success": last_success, "source": latest["assigned_worker_id"], "run_available": False,
                "recent_errors": [{"summary": latest["error"], "at": latest["updated_at"]}] if latest["error"] else [],
            })
        if ctx.google_workspace is not None:
            try:
                gw_snap = ctx.google_workspace.get_worker_activity_snapshot()
                workers = payload.get("workers")
                if isinstance(workers, list) and isinstance(gw_snap.get("worker"), dict):
                    workers.append(gw_snap["worker"])
            except Exception:
                pass
        return payload

    @router.post("/api/ops/automations/{job_id}/run", dependencies=[Depends(require_auth)])
    async def post_ops_automation_run(job_id: str, request: Request) -> dict[str, Any]:
        import time as _time

        allowed_jobs = {
            "intel_crawl",
            "morning_brief",
            "commute_refresh",
            "telegram_inbound",
            "sqlite_backup",
            "dream_consolidation",
            "knowledge_curation",
        }
        if job_id not in allowed_jobs:
            raise HTTPException(status_code=404, detail=f"Unknown automation job: {job_id}")
        if job_id == "morning_brief":
            await require_privileged(request, request.headers.get("authorization"))

        run = ops_engine.start_automation_run(job_id, "manual")
        if run is None:
            raise HTTPException(status_code=409, detail=f"Automation '{job_id}' is already running")
        t0 = _time.monotonic()
        try:
            if job_id == "intel_crawl":
                res = await intel_engine.run_claimed_cycle(run, force=True)
                summary = f"Crawled {res.get('fetched_items', 0)} items"
            elif job_id == "morning_brief":
                campus = store.get_campus() or telemetry_service.radar_cache.get("campus")
                brief = intel_engine.generate_morning_brief(campus_data=campus, force=True, notify=False)
                commute = await ops_engine.get_commute_radar(force=False)
                kulon = ops_engine.get_kulon_studio(campus_cache=store.get_campus())
                tg = await ops_engine.send_telegram_message(
                    ops_engine.format_telegram_brief(morning_brief=brief, commute=commute, kulon=kulon),
                    kind="morning_brief",
                    intel_engine=intel_engine,
                )
                res = {"brief": brief, "telegram": tg}
                summary = f"Brief generated · Telegram {'sent' if tg.get('delivered') else 'fallback'}"
            elif job_id == "commute_refresh":
                res = await ops_engine.get_commute_radar(force=True)
                summary = f"Risk: {res.get('overall_risk', 'unknown')} ({res.get('source', 'fallback')})"
            elif job_id == "telegram_inbound":
                res = await ops_engine.sync_telegram_inbound(second_brain=second_brain, intel_engine=intel_engine)
                summary = f"Ingested {res.get('ingested_count', 0)} Telegram item(s)"
            elif job_id == "sqlite_backup":
                res = ops_engine.run_sqlite_backup(keep=7)
                summary = f"Backed up {len(res.get('databases', []))} SQLite DB(s)"
            elif job_id == "dream_consolidation":
                res = learning_engine.run_dream_consolidation(
                    ops_engine=ops_engine,
                    second_brain=second_brain,
                    intel_engine=intel_engine,
                )
                summary = str(res.get("summary") or "Dream consolidation completed")
            elif job_id == "knowledge_curation":
                lease, decision = ctx.resource_coordinator.try_acquire_with_decision(
                    "intel_curation_manual"
                )
                if lease is None:
                    raise ResourceAdmissionDenied(
                        "intel_curation_manual",
                        str(decision.get("reason") or "resource_admission_denied"),
                    )
                try:
                    res = await asyncio.to_thread(
                        intel_engine.curation.run_curation_cycle,
                        mode="on_demand",
                        dry_run=False,
                        use_stage_b=True,
                        use_llm=False,
                        limit=200,
                        vector_engine=vector_engine,
                    )
                finally:
                    lease.close()
                summary = str(res.get("summary") or "Knowledge curation completed")
            else:  # pragma: no cover - the allowlist above exhausts supported jobs
                raise HTTPException(status_code=404, detail=f"Unknown automation job: {job_id}")

            dur = int((_time.monotonic() - t0) * 1000)
            if job_id != "intel_crawl":
                ops_engine.finish_automation_run(int(run["id"]), "ok", summary)
            if not res.get("ok", True):
                detail = res.get("guard") or res.get("error") or summary
                raise HTTPException(status_code=503 if res.get("guard") else 409, detail=detail)
            return {"ok": True, "job_id": job_id, "summary": summary, "duration_ms": dur, "result": res}
        except HTTPException as exc:
            if job_id != "intel_crawl":
                ops_engine.finish_automation_run(int(run["id"]), "error", str(exc.detail))
            raise
        except ResourceAdmissionDenied as exc:
            ops_engine.finish_automation_run(int(run["id"]), "deferred", exc.reason or "resource_admission_denied")
            return JSONResponse(status_code=503, content={"ok": False, "detail": exc.as_dict()})
        except Exception as exc:
            if job_id != "intel_crawl":
                ops_engine.finish_automation_run(int(run["id"]), "error", str(exc))
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @router.get("/api/ops/logs")
    async def get_ops_logs(
        service: str = Query(default="aoi"),
        lines: int = Query(default=80, ge=10, le=250),
    ) -> dict[str, Any]:
        try:
            return ops_engine.read_service_logs(service=service, lines=lines)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/ops/backup", dependencies=[Depends(require_auth)])
    async def post_ops_backup() -> dict[str, Any]:
        res = ops_engine.run_sqlite_backup(keep=7)
        ops_engine.record_automation_run(
            "sqlite_backup",
            "ok",
            f"Backed up {len(res.get('databases', []))} SQLite DB(s)",
            0,
        )
        return res

    @router.get("/api/ops/alerts")
    async def get_ops_alerts() -> dict[str, Any]:
        return {
            "ok": True,
            "rules": proactive_engine.list_alert_rules(),
            "events": proactive_engine.list_alert_events(limit=30),
        }

    @router.post("/api/ops/alerts/rules", dependencies=[Depends(require_auth)])
    async def post_ops_alert_rule(body: AlertRuleCreateRequest) -> dict[str, Any]:
        try:
            rule = proactive_engine.add_alert_rule(
                label=body.label,
                kind=body.kind,
                target=body.target,
                operator=body.operator,
                threshold=body.threshold,
                cooldown_minutes=body.cooldown_minutes,
            )
            return {"ok": True, "rule": rule}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/ops/alerts/rules/{rule_id}", dependencies=[Depends(require_auth)])
    async def delete_ops_alert_rule(rule_id: int) -> dict[str, Any]:
        deleted = proactive_engine.delete_alert_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Alert rule not found")
        return {"ok": True, "deleted": rule_id}

    @router.post("/api/ops/alerts/evaluate", dependencies=[Depends(require_auth)])
    async def post_ops_alerts_evaluate(body: AlertEvaluateRequest | None = None) -> dict[str, Any]:
        notify = body.notify_telegram if body is not None else True
        return await proactive_engine.evaluate_alerts(
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            campus_data=store.get_campus(),
            notify_telegram=notify,
            personal_os=ctx.personal_os,
        )

    @router.post("/api/ops/kulon/auto-draft", dependencies=[Depends(require_auth)])
    async def post_ops_kulon_auto_draft(body: KulonAutoDraftRequest) -> dict[str, Any]:
        return await proactive_engine.auto_draft_kulon_response(
            course=body.course,
            title=body.title,
            prompt=body.prompt,
            lecturer=body.lecturer,
            filename=body.filename,
            ops_engine=ops_engine,
            second_brain=second_brain,
            vector_engine=vector_engine if resolved_live else None,
        )

    @router.post("/api/ops/calendar/feed-token", dependencies=[Depends(require_auth)])
    async def post_ops_calendar_feed_token() -> dict[str, Any]:
        return {"ok": True, "token": proactive_engine.create_calendar_feed_token()}

    @router.delete("/api/ops/calendar/feed-token", dependencies=[Depends(require_auth)])
    async def delete_ops_calendar_feed_token() -> dict[str, Any]:
        return {"ok": True, "revoked": proactive_engine.revoke_calendar_feed_tokens()}

    @router.get("/api/ops/calendar/feed.ics")
    async def get_ops_calendar_ics(token: str = Query(default="", max_length=120)) -> Response:
        if not token or not proactive_engine.verify_calendar_feed_token(token):
            raise HTTPException(status_code=401, detail="Valid calendar subscription token required")
        task_snapshot = await pocketdock_repository.list_tasks()
        google_snapshot = (
            ctx.google_workspace.list_selected_calendar_events()
            if ctx.google_workspace is not None
            else {"events": []}
        )
        ics_body = proactive_engine.build_combined_ics_feed(
            tasks=task_snapshot["tasks"],
            google_events=google_snapshot.get("events", []),
        )
        return Response(
            content=ics_body,
            media_type="text/calendar; charset=utf-8",
            headers={
                "Content-Disposition": 'inline; filename="aoi-calendar.ics"',
                "Cache-Control": "private, no-store",
            },
        )

    def _event_start_ms(event: dict[str, Any]) -> int | None:
        raw_s = str(event.get("start_iso") or "").strip()
        if not raw_s:
            return None
        try:
            from datetime import timezone as _tz
            from zoneinfo import ZoneInfo as _ZI
            if bool(event.get("all_day")) and len(raw_s) <= 10:
                raw_s = f"{raw_s[:10]}T09:00:00"
            parsed = datetime.fromisoformat(raw_s.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=_ZI(str(event.get("timezone") or "Asia/Jakarta")))
            return int(parsed.astimezone(_tz.utc).timestamp() * 1000)
        except Exception:
            return None

    def _ensure_canonical_event_reminder(event: dict[str, Any], *, source_interface: str = "calendar") -> dict[str, Any] | None:
        """Create or sync a single canonical ReminderService record linked to this calendar event."""
        rem_svc = getattr(ctx, "reminder_service", None)
        if rem_svc is None or not isinstance(event, dict) or not event.get("id"):
            return None
        event_id = str(event["id"])
        rem_min = int(event.get("reminder_minutes") or 0)
        if rem_min <= 0:
            rem_svc.cancel_reminders_for_event(event_id, source_interface=source_interface)
            return None
        start_ms = _event_start_ms(event)
        if start_ms is None:
            return None
        title = f"Reminder · {event.get('title') or 'Calendar event'}"
        updated = rem_svc.sync_event_reminders(
            event_id=event_id,
            title=title,
            start_ms=start_ms,
            source_interface=source_interface,
        )
        if updated > 0:
            return None
        # Check whether an active linked reminder already exists (even if unchanged)
        try:
            existing = rem_svc.list_reminders(view="all", page_size=200).get("items", [])
            for item in existing:
                if str(item.get("event_id") or "") == event_id and item.get("lifecycle_state") not in {"completed", "cancelled", "dismissed"}:
                    return item
        except Exception:
            pass
        scheduled_at_ms = max(int(time.time() * 1000) + 5_000, start_ms - rem_min * 60_000)
        try:
            created = rem_svc.create_reminder(
                title=title,
                description=str(event.get("location") or event.get("notes") or "")[:300],
                scheduled_at_ms=scheduled_at_ms,
                timezone_name=str(event.get("timezone") or "Asia/Jakarta"),
                category=str(event.get("block_category") or "general"),
                event_id=event_id,
                project_id=event.get("project_id"),
                task_id=event.get("task_id"),
                offset_minutes=rem_min,
                source_interface=source_interface,
                idempotency_key=f"cal-evt-{event_id}-{rem_min}",
            )
            if isinstance(created, dict) and isinstance(created.get("reminder"), dict):
                return created["reminder"]
            return created if isinstance(created, dict) else None
        except Exception:
            return None

    @router.get("/api/ops/calendar/events", dependencies=[Depends(require_auth)])
    async def get_ops_calendar_events(
        q: str = Query(default="", max_length=160),
        include_deleted: bool = Query(default=False),
    ) -> dict[str, Any]:
        tasks = await pocketdock_repository.list_tasks()
        intel_snapshot = intel_engine.get_status_snapshot()
        intel_progress = intel_snapshot.get("progress") if isinstance(intel_snapshot.get("progress"), dict) else {}
        system_schedules = ops_engine.get_calendar_schedules(
            intel_auto_enabled=bool(intel_progress.get("auto_scheduler"))
        )
        native_events = proactive_engine.list_calendar_events(query=q, include_deleted=include_deleted)
        google_events: list[dict[str, Any]] = []
        google_connected = False
        google_label = "Google Calendar · Not connected"
        google_status: dict[str, Any] = {
            "available": False,
            "optional": True,
            "state": "not_connected",
            "label": google_label,
        }
        if ctx.google_workspace is not None:
            try:
                google_snapshot = ctx.google_workspace.list_selected_calendar_events()
                raw_google = google_snapshot.get("events", [])
                google_events = proactive_engine.deduplicate_external_events(raw_google, native_events)
                if q.strip():
                    ql = q.strip().lower()
                    google_events = [
                        e for e in google_events
                        if ql in str(e.get("title") or "").lower() or ql in str(e.get("notes") or "").lower()
                    ]
                gs = google_snapshot.get("status") if isinstance(google_snapshot.get("status"), dict) else {}
                google_connected = bool(gs.get("available")) or len(raw_google) > 0
                google_status = {
                    **gs,
                    "available": google_connected,
                    "optional": True,
                    "state": "connected_verified" if google_connected else "not_connected",
                    "label": "Google Calendar · Connected" if google_connected else "Google Calendar · Not connected",
                }
            except Exception:
                google_events = []
        return {
            "ok": True,
            "calendar_status": {
                "state": "native_available",
                "label": "PocketDock Calendar · Active",
                "authority": "aoi",
            },
            "events": native_events,
            "tasks": tasks["tasks"],
            "task_source": tasks["source"],
            "system_schedules": system_schedules,
            "campus_events": proactive_engine.list_campus_calendar_events(),
            "google_events": google_events,
            "google_status": google_status,
        }

    @router.get("/api/ops/calendar/events/{event_id}/history", dependencies=[Depends(require_auth)])
    async def get_ops_calendar_event_history(event_id: str) -> dict[str, Any]:
        return {
            "ok": True,
            "event_id": event_id,
            "history": proactive_engine.list_calendar_event_history(event_id),
        }

    @router.post("/api/ops/calendar/events", dependencies=[Depends(require_auth)])
    async def post_ops_calendar_event(body: CalendarEventCreateRequest) -> dict[str, Any]:
        try:
            evt = proactive_engine.add_calendar_event(
                title=body.title,
                start_iso=body.start_iso,
                end_iso=body.end_iso,
                notes=body.notes,
                location=body.location,
                all_day=body.all_day,
                timezone_name=body.timezone,
                recurrence_rule=body.recurrence_rule,
                reminder_minutes=body.reminder_minutes,
                task_id=body.task_id,
                linked_task_ids=body.linked_task_ids,
                block_category=body.block_category,
                project_id=body.project_id,
                color_token=body.color_token,
                completed=body.completed,
                metadata=body.metadata,
                client_id=body.client_id,
            )
            linked_reminder = _ensure_canonical_event_reminder(evt, source_interface="calendar")
            return {"ok": True, "event": evt, "linked_reminder": linked_reminder}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/ops/calendar/smart-slots", dependencies=[Depends(require_auth)])
    async def get_ops_calendar_smart_slots(
        date: str | None = Query(default=None, max_length=16),
        duration_min: int = Query(default=45, ge=15, le=240),
    ) -> dict[str, Any]:
        google_events: list[dict[str, Any]] = []
        if ctx.google_workspace is not None:
            try:
                google_events = proactive_engine.deduplicate_external_events(
                    ctx.google_workspace.list_selected_calendar_events().get("events", [])
                )
            except Exception:
                google_events = []
        try:
            return proactive_engine.suggest_smart_slots(
                target_date=date,
                duration_min=duration_min,
                google_events=google_events,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.patch("/api/ops/calendar/events/{event_id}", dependencies=[Depends(require_auth)])
    async def patch_ops_calendar_event(event_id: str, body: CalendarEventUpdateRequest) -> dict[str, Any]:
        patch = body.model_dump(exclude_none=True, exclude={"expected_revision", "occurrence_start"})
        try:
            event = proactive_engine.update_calendar_event(
                event_id,
                patch,
                expected_revision=body.expected_revision,
                occurrence_start=body.occurrence_start,
            )
            linked_reminder = None
            if isinstance(event, dict) and not body.occurrence_start:
                linked_reminder = _ensure_canonical_event_reminder(event, source_interface="calendar")
            return {"ok": True, "event": event, "linked_reminder": linked_reminder}
        except CalendarRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.delete("/api/ops/calendar/events/{event_id}", dependencies=[Depends(require_auth)])
    async def delete_ops_calendar_event(event_id: str, body: CalendarEventDeleteRequest) -> dict[str, Any]:
        try:
            result = proactive_engine.delete_calendar_event(
                event_id,
                expected_revision=body.expected_revision,
                occurrence_start=body.occurrence_start,
            )
            rem_svc = getattr(ctx, "reminder_service", None)
            if rem_svc is not None and not body.occurrence_start:
                rem_svc.cancel_reminders_for_event(str(event_id), source_interface="calendar")
            return {"ok": True, **result}
        except CalendarRevisionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/ops/gmail/digest")
    async def get_ops_gmail_digest(limit: int = Query(default=8, ge=1, le=20)) -> dict[str, Any]:
        return await asyncio.to_thread(proactive_engine.fetch_gmail_digest, limit)

    @router.get("/api/ops/github/activity")
    async def get_ops_github_activity(
        username: str = Query(default="halfthew0rldaway", min_length=1, max_length=60),
        force: bool = Query(default=False),
    ) -> dict[str, Any]:
        return await proactive_engine.get_github_activity(username=username, force=force)

    @router.post("/api/ops/briefing/podcast", dependencies=[Depends(require_auth)])
    async def post_ops_briefing_podcast(body: PodcastGenerateRequest | None = None) -> dict[str, Any]:
        send_tg = body.send_to_telegram if body is not None else True
        return await proactive_engine.generate_morning_podcast(
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            campus_data=store.get_campus(),
            send_to_telegram=send_tg,
        )

    @router.get("/api/ops/briefing/podcast/latest")
    async def get_ops_briefing_podcast_latest() -> FileResponse:
        if not proactive_engine.podcast_dir.is_dir():
            raise HTTPException(status_code=404, detail="No morning podcast generated yet")
        mp3s = sorted(proactive_engine.podcast_dir.glob("morning-brief-*.mp3"), reverse=True)
        if not mp3s:
            raise HTTPException(status_code=404, detail="No morning podcast generated yet")
        return FileResponse(
            mp3s[0],
            media_type="audio/mpeg",
            filename=mp3s[0].name,
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/api/ops/digest/url", dependencies=[Depends(require_auth)])
    async def post_ops_digest_url(body: UrlDigestRequest) -> dict[str, Any]:
        try:
            return await proactive_engine.digest_url(
                url=body.url,
                web_intel=web_intel,
                second_brain=second_brain,
                vector_engine=vector_engine if resolved_live else None,
                ops_engine=ops_engine,
                send_to_telegram=body.send_to_telegram,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.get("/api/ops/clipboard")
    async def get_ops_clipboard() -> dict[str, Any]:
        return proactive_engine.get_clipboard()

    @router.post("/api/ops/clipboard", dependencies=[Depends(require_auth)])
    async def post_ops_clipboard(body: ClipboardSetRequest) -> dict[str, Any]:
        return proactive_engine.set_clipboard(text=body.text, device=body.device)

    @router.post("/api/ops/macros/{macro_id}", dependencies=[Depends(require_auth)])
    async def post_ops_macro(macro_id: str) -> dict[str, Any]:
        clean = macro_id.strip().lower()
        steps: list[dict[str, Any]] = []
        if clean == "coding_mode":
            proto_res = await run_protocol("workshop", hours=3.0)
            steps.append({"step": "protocol_workshop", "ok": bool(proto_res.get("ok"))})
            return {"ok": True, "macro": clean, "summary": "Coding Mode activated (Workshop protocol 3h).", "steps": steps}
        if clean == "health_sweep":
            alerts_res = await proactive_engine.evaluate_alerts(
                ops_engine=ops_engine,
                intel_engine=intel_engine,
                campus_data=store.get_campus(),
                notify_telegram=False,
            )
            steps.append({"step": "alerts_sweep", "triggered": alerts_res.get("triggered_count", 0)})
            if resolved_live:
                vec_res = await asyncio.to_thread(
                    vector_engine.sync_all,
                    learning_engine=learning_engine,
                    second_brain=second_brain,
                    intel_engine=intel_engine,
                    store=store,
                    force=False,
                )
                steps.append({"step": "vector_sync", "ok": bool(vec_res.get("ok"))})
            return {"ok": True, "macro": clean, "summary": f"Health Sweep complete ({alerts_res.get('triggered_count', 0)} alerts).", "steps": steps}
        if clean == "kulon_fresh":
            sync_res = await ops_engine.sync_kulon_now()
            steps.append({"step": "kulon_sync", "ok": bool(sync_res.get("ok"))})
            return {"ok": bool(sync_res.get("ok")), "macro": clean, "summary": sync_res.get("summary") or "Kulon sync triggered.", "steps": steps}
        if clean in {"lock_pc", "sleep_pc"}:
            action = "pc_lock" if clean == "lock_pc" else "pc_sleep"
            res = await run_node_action(action)
            steps.append({"step": action, "ok": bool(res.get("ok")), "detail": res.get("stderr") or res.get("stdout") or ""})
            return {"ok": bool(res.get("ok")), "macro": clean, "summary": f"Dispatched {action} to Windows PC.", "steps": steps}
        raise HTTPException(
            status_code=422,
            detail="Unsupported macro. Allowed: coding_mode, health_sweep, kulon_fresh, lock_pc, sleep_pc",
        )

    @router.post("/api/ops/research/deep", dependencies=[Depends(require_auth)])
    async def post_ops_deep_research(body: DeepResearchRequest) -> dict[str, Any]:
        try:
            return await proactive_engine.run_deep_research(
                topic=body.topic,
                second_brain=second_brain,
                vector_engine=vector_engine if resolved_live else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @router.post("/api/ops/wrapped/weekly", dependencies=[Depends(require_auth)])
    async def post_ops_weekly_wrapped(body: WeeklyWrappedRequest | None = None) -> dict[str, Any]:
        send_tg = body.send_to_telegram if body is not None else True
        return await proactive_engine.generate_weekly_wrapped(
            learning_engine=learning_engine,
            ops_engine=ops_engine,
            second_brain=second_brain,
            vector_engine=vector_engine if resolved_live else None,
            campus_data=store.get_campus(),
            send_to_telegram=send_tg,
        )

    return router
