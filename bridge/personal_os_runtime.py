"""Background orchestration for the Personal OS maintenance cycle."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from compute_mesh import CAMPUS_JOB


async def run_autonomous_personal_os_cycle(
    *,
    ops_engine: Any,
    personal_os: Any,
    proactive_engine: Any,
    learning_engine: Any,
    store: Any,
    compute_mesh: Any,
    intel_engine: Any,
    second_brain: Any,
    vector_engine: Any,
    google_workspace: Any = None,
    reminder_service: Any = None,
) -> dict[str, Any]:
    run = ops_engine.start_automation_run("personal_os_cycle", "scheduled")
    if run is None:
        return {"ok": False, "error": "Personal OS cycle already running"}
    try:
        await asyncio.to_thread(
            personal_os.refresh_world_state_from_sources,
            store=store,
            ops_engine=ops_engine,
            compute_mesh=compute_mesh,
            intel_engine=intel_engine,
        )
        if google_workspace is not None:
            from google_monitor import poll_workspace

            try:
                await asyncio.wait_for(poll_workspace(google_workspace), timeout=75)
            except TimeoutError:
                pass
        now = datetime.now(ZoneInfo("Asia/Jakarta"))
        if os.getenv("AOI_KULON_AUTO_SYNC") == "1" and 7 <= now.hour < 21 and await asyncio.to_thread(compute_mesh.campus_is_configured):
            try:
                await asyncio.to_thread(
                    compute_mesh.enqueue_job, job_type=CAMPUS_JOB, payload={}, priority=4,
                    dedup_key=f"kulon:{now.date()}:{now.hour // 4}",
                )
            except ValueError:
                # A full mesh queue can defer this slot without interrupting other maintenance.
                pass
        if reminder_service is not None:
            reminder_result = proactive_engine.queue_calendar_reminders(
                personal_os,
                reminder_service=reminder_service,
            )
        else:
            reminder_result = proactive_engine.queue_calendar_reminders(personal_os)
        personal_os.evaluate_proactive_triggers(ops_engine=ops_engine, store=store)
        await personal_os.deliver_proactive_to_telegram(ops_engine, limit=2)
        await asyncio.to_thread(learning_engine.run_cognitive_cycle)
        await asyncio.to_thread(
            learning_engine.run_cognitive_cycle,
            ops_engine=ops_engine,
            second_brain=second_brain,
            intel_engine=intel_engine,
            vector_engine=vector_engine,
        )
        try:
            from knowledge_lifecycle import KnowledgeLifecycleEngine

            lifecycle = KnowledgeLifecycleEngine(learning_engine, intel_engine=intel_engine)
            await asyncio.to_thread(lifecycle.run_lifecycle_cycle, batch_limit=30)
        except Exception:
            pass
        # Idempotently sync cached GitHub commits & KULON submissions into AOI Event Fabric
        try:
            from event_fabric import AOIEventFabric
            from focus_engine import FocusSessionEngine
            from personal_os_intelligence import PersonalOSIntelligence

            ef = AOIEventFabric(connect_fn=personal_os._connect, lock=personal_os._lock, auto_init=True)
            fe = FocusSessionEngine(connect_fn=personal_os._connect, lock=personal_os._lock, event_fabric=ef, auto_init=True)
            pi = PersonalOSIntelligence(connect_fn=personal_os._connect, lock=personal_os._lock, event_fabric=ef, focus_engine=fe, auto_init=True)
            await asyncio.to_thread(pi.sync_external_activity_to_fabric, store=store)
        except Exception:
            pass
        ops_engine.finish_automation_run(
            int(run["id"]),
            "ok",
            "Personal OS refresh and cognitive cycle completed; "
            f"queued {reminder_result.get('queued', 0)} calendar reminder(s)",
        )
        return {"ok": True, "run_id": run["id"], "calendar_reminders": reminder_result}
    except asyncio.CancelledError:
        ops_engine.finish_automation_run(int(run["id"]), "cancelled", "Personal OS cycle cancelled")
        raise
    except Exception as exc:
        ops_engine.finish_automation_run(int(run["id"]), "error", str(exc))
        raise
