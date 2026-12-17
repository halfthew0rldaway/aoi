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
            )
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
    """Background loop for PersistentScheduler reminders + 12-Hour Telegram Digest Engine."""
    import asyncio
    import os
    import httpx as _httpx
    from notification_intelligence import NotificationIntelligenceEngine
    from pocketdock_repository import PocketDockRepository
    from unified_pos import UnifiedPersonalOS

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

    def _tg_post(text: str, reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
        tg_tok = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        tg_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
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
            return {"ok": ok_flag, "delivered": ok_flag, "status": "delivered" if ok_flag else "failed", "message_id": msg_id}
        except Exception as exc:
            return {"ok": False, "delivered": False, "error": f"telegram_err:{type(exc).__name__}"}

    def _deliver_notification(channel: str, job: dict[str, Any]) -> dict[str, Any]:
        payload = job.get("payload") or {}
        title = str(payload.get("title") or payload.get("reminder_id") or job.get("entity_id") or "Reminder")
        if channel == "telegram":
            return _tg_post(f"⏰ Friday Reminder: {title}")
        if channel == "aoi_web":
            return {"ok": True, "status": "sent"}
        return {"ok": False, "error": f"channel_{channel}_not_configured_for_push"}

    while True:
        try:
            if sched_upos.conditions is not None:
                await sched_upos.conditions.evaluate_due_conditions()
            if sched_upos.scheduler is not None:
                await asyncio.to_thread(
                    sched_upos.scheduler.run_due_jobs,
                    deliver_fn=_deliver_notification,
                    worker_id="aoi-batam-primary",
                    channels=("telegram", "aoi_web"),
                )
            notif_eng = getattr(ctx, "notification_intel", None)
            if notif_eng is None:
                notif_eng = NotificationIntelligenceEngine(
                    connect_fn=ctx.personal_os._connect,
                    lock=ctx.personal_os._lock,
                )
                ctx.notification_intel = notif_eng
            await asyncio.to_thread(notif_eng.run_due_digest_if_ready, send_fn=_tg_post)
        except Exception:
            pass
        await asyncio.sleep(30)
