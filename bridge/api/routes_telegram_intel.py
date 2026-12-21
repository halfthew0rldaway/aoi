"""FastAPI router for Friday Telegram Notification Intelligence & Command Center."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from api.context import AppContext


class NotificationIngestRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    summary: str = Field("", max_length=1500)
    category: str = Field("general", max_length=64)
    topic: str = Field("", max_length=120)
    source: str = Field("aoi", max_length=100)
    source_url: str = Field("", max_length=500)
    source_ts: str = Field("", max_length=64)
    geo_location: str = Field("", max_length=120)
    severity: str = Field("low", max_length=32)
    confidence: float = Field(0.72, ge=0.0, le=1.0)
    official_alert: bool = False
    direct_personal_impact: bool = False
    fingerprint: str | None = None
    deliver_if_immediate: bool = True


class DigestRunRequest(BaseModel):
    window_key: str | None = None
    window_label: str = "12-Hour Briefing"
    dry_run: bool = True
    respect_quiet_hours: bool = True


class PreferencesPatchRequest(BaseModel):
    patch: dict[str, Any]


class NLCommandRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)


class TelegramCommandRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=64)
    sender_id: str = Field(..., min_length=1, max_length=64)
    args: str = Field("", max_length=500)


class TelegramCallbackRequest(BaseModel):
    callback_data: str = Field(..., min_length=1, max_length=128)
    sender_id: str = Field(..., min_length=1, max_length=64)


def build_router(ctx: AppContext) -> APIRouter:
    router = APIRouter(tags=["telegram-intelligence"])

    def _get_engines():
        from notification_intelligence import NotificationIntelligenceEngine
        from telegram_experience import TelegramExperienceEngine

        if not hasattr(ctx, "notification_intel") or ctx.notification_intel is None:
            ctx.notification_intel = NotificationIntelligenceEngine(
                connect_fn=ctx.personal_os._connect,
                lock=ctx.personal_os._lock,
            )
        if not hasattr(ctx, "telegram_experience") or ctx.telegram_experience is None:
            ctx.telegram_experience = TelegramExperienceEngine(
                notif_engine=ctx.notification_intel,
                reminder_service=ctx.reminder_service,
            )
        elif ctx.reminder_service is not None and getattr(ctx.telegram_experience, "reminders", None) is None:
            ctx.telegram_experience.reminders = ctx.reminder_service
        return ctx.notification_intel, ctx.telegram_experience

    @router.get("/api/telegram/intelligence/status", dependencies=[Depends(ctx.require_auth)])
    async def get_status() -> dict[str, Any]:
        notif, _ = _get_engines()
        return notif.get_observability_status()

    @router.get("/api/telegram/intelligence/preferences", dependencies=[Depends(ctx.require_auth)])
    async def get_preferences() -> dict[str, Any]:
        notif, _ = _get_engines()
        return {"ok": True, "preferences": notif.get_preferences()}

    @router.patch("/api/telegram/intelligence/preferences", dependencies=[Depends(ctx.require_auth)])
    async def patch_preferences(body: PreferencesPatchRequest) -> dict[str, Any]:
        notif, _ = _get_engines()
        updated = notif.update_preferences(body.patch)
        return {"ok": True, "preferences": updated}

    @router.post("/api/telegram/intelligence/preferences/reset", dependencies=[Depends(ctx.require_auth)])
    async def reset_preferences() -> dict[str, Any]:
        notif, _ = _get_engines()
        return {"ok": True, "preferences": notif.reset_preferences()}

    @router.post("/api/telegram/intelligence/ingest", dependencies=[Depends(ctx.require_auth)])
    async def ingest_event(body: NotificationIngestRequest) -> dict[str, Any]:
        notif, _ = _get_engines()
        import asyncio

        send_fn = None
        if body.deliver_if_immediate:
            loop = asyncio.get_running_loop()

            def _sync_send(text: str, reply_markup: dict[str, Any] | None) -> dict[str, Any]:
                fut = asyncio.run_coroutine_threadsafe(
                    ctx.ops_engine.send_telegram_message(
                        text,
                        kind="critical_alert",
                        intel_engine=ctx.intel_engine,
                        urgency="critical",
                        reply_markup=reply_markup,
                    ),
                    loop,
                )
                return fut.result(timeout=12.0)

            send_fn = _sync_send

        return await asyncio.to_thread(
            notif.ingest_event,
            body.model_dump(),
            send_fn=send_fn,
        )

    @router.post("/api/telegram/intelligence/digest/run", dependencies=[Depends(ctx.require_auth)])
    async def run_digest(body: DigestRunRequest) -> dict[str, Any]:
        notif, _ = _get_engines()
        import asyncio
        from datetime import datetime, timezone

        wkey = body.window_key or datetime.now(timezone.utc).strftime("%Y-%m-%d:%H")
        send_fn = None
        if not body.dry_run:
            loop = asyncio.get_running_loop()

            def _sync_send(text: str, reply_markup: dict[str, Any] | None) -> dict[str, Any]:
                fut = asyncio.run_coroutine_threadsafe(
                    ctx.ops_engine.send_telegram_message(
                        text,
                        kind="digest_briefing",
                        intel_engine=ctx.intel_engine,
                        reply_markup=reply_markup,
                    ),
                    loop,
                )
                return fut.result(timeout=12.0)

            send_fn = _sync_send

        return await asyncio.to_thread(
            notif.deliver_digest,
            window_key=wkey,
            window_label=body.window_label,
            send_fn=send_fn,
            dry_run=body.dry_run,
            respect_quiet_hours=body.respect_quiet_hours,
        )

    @router.post("/api/telegram/intelligence/nl", dependencies=[Depends(ctx.require_auth)])
    async def nl_settings(body: NLCommandRequest) -> dict[str, Any]:
        notif, _ = _get_engines()
        return notif.handle_nl_command(body.text)

    @router.post("/api/telegram/experience/command", dependencies=[Depends(ctx.require_auth)])
    async def run_command(body: TelegramCommandRequest) -> dict[str, Any]:
        _, exp = _get_engines()
        return exp.handle_command(body.command, sender_id=body.sender_id, args=body.args)

    @router.post("/api/telegram/experience/callback", dependencies=[Depends(ctx.require_auth)])
    async def run_callback(body: TelegramCallbackRequest) -> dict[str, Any]:
        _, exp = _get_engines()
        return exp.handle_callback(body.callback_data, sender_id=body.sender_id)

    return router


async def run_persistent_scheduler_loop(ctx: AppContext) -> None:
    """Background loop for canonical ReminderService + PersistentScheduler + 12-Hour Telegram Digest."""
    import asyncio
    import html as _html
    import logging
    import os
    import httpx as _httpx
    from notification_intelligence import NotificationIntelligenceEngine
    from persistent_scheduler import default_worker_id
    from pocketdock_repository import PocketDockRepository
    from unified_pos import UnifiedPersonalOS

    logger = logging.getLogger("aoi.scheduler")
    worker_id = default_worker_id()

    await asyncio.sleep(15)
    pd_repo = PocketDockRepository(
        base_url=os.getenv("POCKETDOCK_URL", "http://127.0.0.1:18880"),
        api_key=os.getenv("POCKETDOCK_API_KEY", ""),
        store=ctx.store,
        ops_engine=ctx.ops_engine,
        live_mode=ctx.live_mode,
    )
    sched_upos = UnifiedPersonalOS(
        pocketdock_repository=pd_repo,
        personal_os=ctx.personal_os,
        second_brain=ctx.second_brain,
        ops_engine=ctx.ops_engine,
    )
    rem_svc = ctx.reminder_service
    if rem_svc is not None:
        rem_svc.ensure_schema()
        rem_svc.migrate_legacy_pos_calendar_events(ctx.proactive_engine)
        sched_upos.reminders = rem_svc
        sched_upos.scheduler = rem_svc.scheduler

    def _resolve_tg_creds() -> tuple[str, str]:
        if ctx.ops_engine is not None and hasattr(ctx.ops_engine, "_telegram_creds"):
            creds = ctx.ops_engine._telegram_creds()
            tok = str(creds[0] or "").strip() if len(creds) >= 1 else ""
            chat = str(creds[1] or "").strip() if len(creds) >= 2 else ""
            if tok and chat:
                return tok, chat
        return os.getenv("TELEGRAM_BOT_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()

    def _tg_post(text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
        tg_tok, tg_chat = _resolve_tg_creds()
        if not tg_tok or not tg_chat:
            return {"ok": False, "delivered": False, "error": "telegram_credentials_unconfigured"}
        payload_tg: dict[str, Any] = {
            "chat_id": tg_chat,
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload_tg["reply_markup"] = reply_markup
        try:
            r = _httpx.post(f"https://api.telegram.org/bot{tg_tok}/sendMessage", json=payload_tg, timeout=10.0)
            body = r.json() if r.status_code == 200 else {}
            ok_flag = r.status_code == 200 and body.get("ok") is True
            msg_id = (body.get("result") or {}).get("message_id") if ok_flag else None
            err = None if ok_flag else str(body.get("description") or f"http_{r.status_code}")
            if ctx.ops_engine is not None and hasattr(ctx.ops_engine, "_log_telegram_event"):
                try:
                    ctx.ops_engine._log_telegram_event("outbound", "reminder", text[:160], ok_flag, err or "")
                except Exception:
                    pass
            return {
                "ok": ok_flag,
                "delivered": ok_flag,
                "provider": "telegram",
                "status": "delivered" if ok_flag else "failed",
                "message_id": msg_id,
                "error": err,
            }
        except Exception as exc:
            return {"ok": False, "delivered": False, "provider": "telegram", "error": f"telegram_err:{type(exc).__name__}"}

    def _tg_edit(message_id: int | str, text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
        tg_tok, tg_chat = _resolve_tg_creds()
        if not tg_tok or not tg_chat:
            return {"ok": False, "error": "telegram_credentials_unconfigured"}
        payload_edit: dict[str, Any] = {
            "chat_id": tg_chat,
            "message_id": int(message_id),
            "text": text[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            payload_edit["reply_markup"] = reply_markup
        last_err = ""
        for attempt in range(2):
            try:
                r = _httpx.post(f"https://api.telegram.org/bot{tg_tok}/editMessageText", json=payload_edit, timeout=10.0)
                body = r.json() if r.content else {}
                if r.status_code == 200 and body.get("ok") is True:
                    return {"ok": True, "status_code": r.status_code}
                desc = str(body.get("description") or "")
                if "message is not modified" in desc.lower():
                    return {"ok": True, "status_code": r.status_code, "unchanged": True}
                last_err = desc or f"http_{r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    return {"ok": False, "status_code": r.status_code, "error": last_err}
            except Exception as exc:
                last_err = f"telegram_edit_err:{type(exc).__name__}"
            if attempt == 0:
                import time as _t

                _t.sleep(0.35)
        return {"ok": False, "error": last_err or "telegram_edit_failed"}

    from telegram_experience import (
        build_reminder_inline_keyboard,
        format_reminder_telegram_message,
        sync_telegram_message_state,
    )

    if rem_svc is not None:
        import queue as _queue
        import threading as _threading

        _tg_edit_queue: _queue.Queue[tuple[dict[str, Any], str, str]] = _queue.Queue(maxsize=64)

        def _tg_edit_worker() -> None:
            while True:
                rem_obj, src_if, ev_type = _tg_edit_queue.get()
                try:
                    res_ed = sync_telegram_message_state(
                        reminder=rem_obj,
                        edit_fn=_tg_edit,
                        source_interface=src_if,
                        event_type=ev_type,
                    )
                    rid_ed = str(rem_obj.get("id") or "")
                    if rid_ed and not res_ed.get("skipped"):
                        try:
                            rem_svc.record_telegram_edit_status(
                                rid_ed,
                                ok=bool(res_ed.get("ok")),
                                detail=str(res_ed.get("error") or ("unchanged" if res_ed.get("unchanged") else "edited")),
                            )
                        except Exception:
                            pass
                    if not res_ed.get("ok") and not res_ed.get("skipped"):
                        logger.warning("Telegram edit-in-place failed for %s: %s", rem_obj.get("id"), res_ed.get("error"))
                except Exception as exc:
                    logger.warning("Telegram edit-in-place exception: %s", exc)
                finally:
                    _tg_edit_queue.task_done()

        _threading.Thread(target=_tg_edit_worker, name="aoi-tg-edit-sync", daemon=True).start()

        def _on_rem_event(ev: dict[str, Any]) -> None:
            ev_type = str(ev.get("event_type") or "")
            src_if = str(ev.get("source_interface") or "")
            if ev_type not in ("acknowledged", "dismissed", "snoozed", "rescheduled", "updated", "completed", "cancelled"):
                return
            rem_obj = (ev.get("payload") or {}).get("reminder")
            if not isinstance(rem_obj, dict):
                return
            meta = rem_obj.get("metadata") if isinstance(rem_obj.get("metadata"), dict) else {}
            if not meta.get("telegram_message_id"):
                return
            try:
                _tg_edit_queue.put_nowait((rem_obj, src_if, ev_type))
            except _queue.Full:
                logger.warning("Telegram edit-in-place queue full; dropping stale edit for %s", rem_obj.get("id"))

        # CRITICAL: Register as client_kind="internal" so this listener NEVER fools has_active_subscribers()!
        rem_svc.subscribe(_on_rem_event, client_kind="internal")

    def _deliver_notification(channel: str, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        rid = str(job.get("reminder_id") or payload.get("reminder_id") or job.get("entity_id") or "")
        step_idx = int(job.get("escalation_step_idx") or payload.get("escalation_step_idx") or 0)
        title = str(payload.get("title") or rid or "Reminder")
        desc = str(payload.get("description") or "").strip()

        # Re-check live reminder state immediately before any external side effect
        rem_obj = rem_svc.get_reminder(rid) if (rem_svc is not None and rid) else None
        if rem_obj is not None and (
            rem_obj.get("muted") or rem_obj.get("lifecycle_state") in ("acknowledged", "completed", "cancelled", "expired")
        ):
            return {
                "ok": False,
                "retryable": False,
                "provider": channel,
                "status": "already_resolved",
                "error": "reminder_already_resolved",
            }

        if channel == "telegram":
            if rem_obj is not None:
                settings = rem_svc.get_settings()
                body = format_reminder_telegram_message(rem_obj, escalation_step_idx=step_idx)
                kb = build_reminder_inline_keyboard(
                    rid,
                    default_snooze_min=int(settings.get("default_snooze_minutes") or 15),
                    revision=int(rem_obj.get("revision") or 1),
                )
                return _tg_post(body, reply_markup=kb)
            safe_title = _html.escape(title)
            body = f"⏰ <b>Friday Reminder</b>: {safe_title}"
            if desc:
                body += f"\n{_html.escape(desc[:300])}"
            return _tg_post(body)
        if channel == "phone_call":
            from telephony_ring import TelephonyRingService

            with ctx.personal_os._lock:
                tel_svc = getattr(ctx, "telephony_service", None)
                if tel_svc is None and rem_svc is not None:
                    tel_svc = TelephonyRingService(
                        rem_svc,
                        workspace_dir=getattr(ctx.store, "workspace_dir", None),
                    )
                    setattr(ctx, "telephony_service", tel_svc)
            if tel_svc is None:
                return {"ok": False, "retryable": False, "provider": "telephony", "error": "telephony_service_unavailable"}
            ring_sec = payload.get("ring_duration_sec")
            res = tel_svc.trigger_wake_ring(
                reminder=rem_obj,
                ring_duration_sec=int(ring_sec) if ring_sec else None,
                job_id=job.get("id"),
                step_idx=step_idx,
            )
            if not res.get("ok") and res.get("fallback_required"):
                # Automatic Telegram fallback once (never loop 4-6 retries on fallback success!)
                fallback_msg = (
                    f"⚠️ <b>Phone Wake-Up Ring Unavailable</b> (<code>{_html.escape(str(res.get('error') or 'failed'))}</code>)\n"
                    f"🔔 <b>{_html.escape(title)}</b>"
                )
                if rem_obj is not None:
                    kb = build_reminder_inline_keyboard(rid, revision=int(rem_obj.get("revision") or 1))
                    fb_res = _tg_post(fallback_msg, reply_markup=kb)
                else:
                    fb_res = _tg_post(fallback_msg)
                if fb_res.get("ok"):
                    return {
                        "ok": True,
                        "delivered": True,
                        "provider": "telegram_fallback",
                        "status": "fallback_delivered",
                        "message_id": fb_res.get("message_id"),
                        "attempt_id": res.get("attempt_id"),
                        "original_phone_error": res.get("error"),
                    }
            return res
        if channel in ("web", "aoi_web", "desktop", "desktop_notch"):
            # Only report delivered if an actual real-time client UI subscriber is attached;
            # never count internal backend listeners or mask failures with fake success.
            if rem_svc is not None and rem_svc.has_active_subscribers(channel=channel):
                return {"ok": True, "provider": channel, "status": "delivered"}
            return {"ok": False, "provider": channel, "error": f"no_active_{channel}_subscriber"}
        return {"ok": False, "provider": channel, "error": f"channel_{channel}_not_configured_for_push"}

    from notification_grouper import format_grouped_telegram_bundle

    def _deliver_grouped_bundle(jobs: list[dict[str, Any]], group_id: str) -> dict[str, Any]:
        # Filter out any jobs resolved since claiming
        live_jobs: list[dict[str, Any]] = []
        for jb in jobs:
            rid = str(jb.get("reminder_id") or (jb.get("payload") or {}).get("reminder_id") or jb.get("entity_id") or "")
            rem = rem_svc.get_reminder(rid) if (rem_svc is not None and rid) else None
            if rem is not None and (rem.get("muted") or rem.get("lifecycle_state") in ("acknowledged", "completed", "cancelled", "expired")):
                continue
            live_jobs.append(jb)
        if not live_jobs:
            return {"ok": True, "channel": "web", "status": "already_resolved"}
        body, kb = format_grouped_telegram_bundle(live_jobs, group_id=group_id)
        tg_res = _tg_post(body, reply_markup=kb if kb else None)
        if tg_res.get("ok"):
            if rem_svc is not None and tg_res.get("message_id"):
                for jb in live_jobs:
                    b_rid = str(jb.get("reminder_id") or (jb.get("payload") or {}).get("reminder_id") or jb.get("entity_id") or "")
                    if b_rid:
                        try:
                            rem_svc.record_telegram_message_ref(
                                b_rid,
                                message_id=tg_res["message_id"],
                                is_bundle=True,
                                bundle_id=group_id,
                            )
                        except Exception:
                            pass
            return {**tg_res, "channel": "telegram", "grouped": True, "group_id": group_id}
        if rem_svc is not None and rem_svc.has_active_subscribers():
            return {"ok": True, "channel": "web", "status": "delivered", "grouped": True, "group_id": group_id}
        return tg_res

    from reminder_conditions import ReminderConditionEngine
    from reminder_intelligence import ReminderIntelligenceEngine
    from reminder_briefing import ReminderBriefingEngine

    cond_engine = (
        ReminderConditionEngine(
            reminder_service=rem_svc,
            proactive_engine=ctx.proactive_engine,
            ops_engine=ctx.ops_engine,
            intel_engine=ctx.intel_engine,
            google_workspace=ctx.google_workspace,
            personal_os=ctx.personal_os,
        )
        if rem_svc is not None
        else None
    )
    intel_rem_engine = (
        ReminderIntelligenceEngine(
            reminder_service=rem_svc,
            proactive_engine=ctx.proactive_engine,
            store=ctx.store,
        )
        if rem_svc is not None
        else None
    )
    briefing_engine = (
        ReminderBriefingEngine(
            reminder_service=rem_svc,
            intelligence_engine=intel_rem_engine,
            proactive_engine=ctx.proactive_engine,
            ops_engine=ctx.ops_engine,
            store=ctx.store,
        )
        if rem_svc is not None
        else None
    )

    while True:
        sleep_sec = 30.0
        try:
            if sched_upos.conditions is not None:
                await sched_upos.conditions.evaluate_due_conditions()
            if cond_engine is not None:
                await asyncio.to_thread(cond_engine.evaluate_due_rules)
            if sched_upos.scheduler is not None:
                rem_settings = rem_svc.get_settings() if rem_svc is not None else {}
                run_res = await asyncio.to_thread(
                    sched_upos.scheduler.run_due_jobs,
                    deliver_fn=_deliver_notification,
                    worker_id=worker_id,
                    channels=("telegram", "desktop", "web"),
                    skip_job_types=("conditional",),
                    on_job_outcome=rem_svc.handle_scheduler_outcome if rem_svc is not None else None,
                    grouping_enabled=bool(rem_settings.get("grouping_enabled", True)),
                    grouping_window_ms=int(rem_settings.get("grouping_window_min") or 5) * 60_000,
                    deliver_group_fn=_deliver_grouped_bundle,
                    presence_fn=rem_svc.get_channel_presence if rem_svc is not None else None,
                    cross_device_dedup_enabled=bool(rem_settings.get("cross_device_dedup_enabled", True)),
                )
                if isinstance(run_res, dict) and int(run_res.get("claimed") or 0) >= 20:
                    sleep_sec = 1.0
            if briefing_engine is not None:
                from datetime import datetime as _dt
                from zoneinfo import ZoneInfo as _ZI

                b_prefs = briefing_engine.get_preferences()
                b_now = _dt.now(_ZI(b_prefs.get("timezone") or "Asia/Jakarta"))
                hm = b_now.strftime("%H:%M")
                day3 = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[b_now.weekday()]
                if b_prefs.get("daily_enabled") and hm == b_prefs.get("daily_time"):
                    await asyncio.to_thread(briefing_engine.deliver_briefing, "daily", send_fn=_tg_post)
                if b_prefs.get("weekly_enabled") and day3 == b_prefs.get("weekly_day") and hm == b_prefs.get("weekly_time"):
                    await asyncio.to_thread(briefing_engine.deliver_briefing, "weekly", send_fn=_tg_post)
                # Sunday 20:00 deduplicated Weekly Receipts Digest (reuses existing loop, zero new daemon)
                if day3 == "sun" and hm == "20:00":
                    try:
                        from api.routes_living_os import get_living_services as _get_living

                        _, _, _pi = _get_living(ctx)
                        await asyncio.to_thread(
                            _pi.deliver_weekly_receipt_telegram,
                            send_fn=_tg_post,
                            reminder_service=rem_svc,
                            token_ledger=getattr(ctx, "token_ledger", None),
                            tz_name=b_prefs.get("timezone") or "Asia/Jakarta",
                        )
                    except Exception as _rec_exc:
                        logger.warning("Weekly receipts Telegram delivery error: %s", _rec_exc)
            notif_eng = getattr(ctx, "notification_intel", None)
            if notif_eng is None:
                notif_eng = NotificationIntelligenceEngine(
                    connect_fn=ctx.personal_os._connect,
                    lock=ctx.personal_os._lock,
                )
                ctx.notification_intel = notif_eng
            await asyncio.to_thread(notif_eng.run_due_digest_if_ready, send_fn=_tg_post)
        except Exception as exc:
            logger.warning("Persistent scheduler loop error: %s", exc)
            setattr(ctx, "_last_scheduler_loop_error", f"{type(exc).__name__}: {exc}")
        await asyncio.sleep(sleep_sec)
