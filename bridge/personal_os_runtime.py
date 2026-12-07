"""Background orchestration for the Personal OS maintenance cycle."""

from __future__ import annotations

import asyncio
from typing import Any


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
