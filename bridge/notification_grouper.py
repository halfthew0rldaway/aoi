"""
Phase N5 — Smart Notification Coalescing & Channel-Presence Routing (`notification_grouper.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Groups multiple `low` and `normal` reminders due close together into a single clean bundle,
while strictly enforcing two safety invariants:
1. NEVER groups or delays `high`, `urgent`, `critical`, `wake_up`, or `allow_phone_call` reminders.
2. Records per-reminder delivery receipts & honors cross-device presence deduplication
   only for non-urgent notifications when an active Web/Desktop surface is currently focused.
"""

from __future__ import annotations

import html
import uuid
from typing import Any

URGENT_BYPASS_PRIORITIES = frozenset({"high", "urgent", "critical"})


def is_groupable_job(job: dict[str, Any]) -> bool:
    """Return True strictly for non-urgent, non-escalating, non-wake-up reminder jobs."""
    payload = job.get("payload") or {}
    prio = str(job.get("priority") or payload.get("priority") or "normal").strip().lower()
    if prio in URGENT_BYPASS_PRIORITIES:
        return False
    if str(payload.get("reminder_type") or "").strip().lower() == "wake_up":
        return False
    if str(payload.get("category") or "").strip().lower() in ("wake_up", "emergency"):
        return False
    if bool(payload.get("allow_phone_call")) or bool(payload.get("bypass_quiet_hours")):
        return False
    if int(job.get("escalation_step_idx") or payload.get("escalation_step_idx") or 0) > 0:
        return False
    return True


def partition_due_jobs(
    jobs: list[dict[str, Any]],
    *,
    grouping_enabled: bool = True,
    window_ms: int = 300_000,
) -> dict[str, Any]:
    """
    Split claimed due reminder jobs into:
    - `immediate`: urgent/high/critical/wake-up/escalating jobs + singleton normal jobs
    - `groups`: list of bundles (each >= 2 low/normal jobs within `window_ms` of each other)
    """
    if not grouping_enabled or len(jobs) < 2:
        return {"immediate": list(jobs), "groups": []}

    immediate: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for job in jobs:
        if is_groupable_job(job):
            candidates.append(job)
        else:
            immediate.append(job)

    if len(candidates) < 2:
        return {"immediate": list(jobs), "groups": []}

    candidates.sort(key=lambda j: int(j.get("run_at_ms") or 0))
    clusters: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = [candidates[0]]
    anchor_ms = int(candidates[0].get("run_at_ms") or 0)
    for job in candidates[1:]:
        run_ms = int(job.get("run_at_ms") or 0)
        if abs(run_ms - anchor_ms) <= max(60_000, int(window_ms)):
            cur.append(job)
        else:
            clusters.append(cur)
            cur = [job]
            anchor_ms = run_ms
    clusters.append(cur)

    groups: list[dict[str, Any]] = []
    for cl in clusters:
        if len(cl) >= 2:
            groups.append(
                {
                    "group_id": f"grp-{uuid.uuid4().hex[:8]}",
                    "jobs": cl,
                    "reminder_ids": [
                        str(j.get("reminder_id") or (j.get("payload") or {}).get("reminder_id") or j.get("entity_id") or "")
                        for j in cl
                    ],
                }
            )
        else:
            immediate.extend(cl)

    return {"immediate": immediate, "groups": groups}


def select_delivery_channels_with_presence(
    requested_channels: list[str],
    *,
    priority: str = "normal",
    ack_required: bool = False,
    presence: dict[str, Any] | None = None,
    cross_device_dedup_enabled: bool = True,
) -> dict[str, Any]:
    """
    Apply presence-aware cross-device deduplication.
    - High / urgent / critical / ack-required reminders ALWAYS fan out across all requested channels.
    - For low/normal non-ack reminders, if Desktop or Web is actively focused, prioritize the
      focused interactive channel and suppress redundant Telegram ping noise.
    """
    chans = list(requested_channels or ["telegram", "desktop", "web"])
    prio = (priority or "normal").strip().lower()
    if (
        not cross_device_dedup_enabled
        or not isinstance(presence, dict)
        or prio in URGENT_BYPASS_PRIORITIES
        or ack_required
        or "phone_call" in chans
    ):
        return {"channels": chans, "dedup_applied": False, "suppressed": []}

    focused_interactive = [
        ch for ch in ("desktop", "web")
        if ch in chans and bool((presence.get(ch) or {}).get("focused")) and bool((presence.get(ch) or {}).get("available"))
    ]
    if focused_interactive and "telegram" in chans:
        suppressed = [c for c in chans if c == "telegram"]
        selected = [c for c in chans if c != "telegram"]
        return {"channels": selected, "dedup_applied": True, "suppressed": suppressed, "active_channel": focused_interactive[0]}

    return {"channels": chans, "dedup_applied": False, "suppressed": []}


def format_grouped_telegram_bundle(jobs: list[dict[str, Any]], *, group_id: str) -> tuple[str, dict[str, Any]]:
    """Format a compact grouped Telegram message + inline quick buttons for bundled low/normal reminders."""
    lines: list[str] = [f"🔔 <b>{len(jobs)} Reminders Due Together</b>"]
    buttons: list[list[dict[str, str]]] = []
    for idx, job in enumerate(jobs[:8], start=1):
        payload = job.get("payload") or {}
        rid = str(job.get("reminder_id") or payload.get("reminder_id") or job.get("entity_id") or "")
        title = html.escape(str(payload.get("title") or rid or "Reminder"))
        cat = html.escape(str(payload.get("category") or "personal"))
        lines.append(f"{idx}. <b>{title}</b> <i>[{cat}]</i>")
        if rid and idx <= 4:
            buttons.append(
                [
                    {"text": f"✓ Ack #{idx}", "callback_data": f"aoirem:ack:{rid}"},
                    {"text": f"💤 +15m #{idx}", "callback_data": f"aoirem:snz15:{rid}"},
                ]
            )
    lines.append(f"\n<code>bundle:{html.escape(group_id)}</code>")
    reply_markup = {"inline_keyboard": buttons} if buttons else {}
    return "\n".join(lines), reply_markup
