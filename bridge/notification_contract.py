"""
Canonical Notification Severity, Identity & Presentation Contract (`notification_contract.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Provides ONE authoritative mapping for:
- Stable notification identity (`notification_id`) linked to canonical `reminder_id` & `revision`.
- 6-tier severity classification (`informational`, `low`, `normal`, `high`, `urgent`, `critical`).
- Unified attention level, motion profile, finite shake repetition count, outline color token,
  sound cue, auto-dismiss policy, overdue calculation, and actionable button set.
- Consumed by backend SSE events, Telegram formatter/callbacks, AOI Web App, and Friday Desktop Notch
  so no surface duplicates or drifts from canonical severity logic.
"""

from __future__ import annotations

import time
from typing import Any

SEVERITY_RANK: dict[str, int] = {
    "informational": 0,
    "low": 1,
    "normal": 2,
    "high": 3,
    "urgent": 4,
    "critical": 5,
}

# Canonical visual & motion semantics shared by Web App and Desktop Notch
SEVERITY_PROFILES: dict[str, dict[str, Any]] = {
    "informational": {
        "label": "Info",
        "attention_level": "subtle",
        "outline_token": "neutral",
        "outline_hex": "#7a6982",
        "motion_profile": "fade",
        "shake_repeats": 0,
        "animation_duration_ms": 220,
        "sound_cue": "none",
        "auto_dismiss_ms": 4500,
    },
    "low": {
        "label": "Low",
        "attention_level": "gentle",
        "outline_token": "muted",
        "outline_hex": "#a9dcc8",
        "motion_profile": "fade",
        "shake_repeats": 0,
        "animation_duration_ms": 240,
        "sound_cue": "none",
        "auto_dismiss_ms": 5500,
    },
    "normal": {
        "label": "Normal",
        "attention_level": "standard",
        "outline_token": "cobalt",
        "outline_hex": "#5475f0",
        "motion_profile": "slide",
        "shake_repeats": 0,
        "animation_duration_ms": 280,
        "sound_cue": "soft",
        "auto_dismiss_ms": 8000,
    },
    "high": {
        "label": "High",
        "attention_level": "elevated",
        "outline_token": "amber",
        "outline_hex": "#f59e0b",
        "motion_profile": "pulse",
        "shake_repeats": 1,
        "animation_duration_ms": 460,
        "sound_cue": "chime",
        "auto_dismiss_ms": 14000,
    },
    "urgent": {
        "label": "Urgent",
        "attention_level": "urgent",
        "outline_token": "coral",
        "outline_hex": "#f04432",
        "motion_profile": "shake_medium",
        "shake_repeats": 2,
        "animation_duration_ms": 620,
        "sound_cue": "alert",
        "auto_dismiss_ms": 0,  # sticky until user acts
    },
    "critical": {
        "label": "Critical",
        "attention_level": "critical",
        "outline_token": "crimson",
        "outline_hex": "#dc2626",
        "motion_profile": "shake_strong",
        "shake_repeats": 3,
        "animation_duration_ms": 740,
        "sound_cue": "urgent",
        "auto_dismiss_ms": 0,  # sticky until user acts
    },
}

DEFAULT_NOTIFICATION_EXPERIENCE_SETTINGS: dict[str, Any] = {
    "notification_animation_enabled": True,
    "notch_shake_enabled": True,
    "animation_intensity": "balanced",  # subtle | balanced | strong
    "sound_enabled": False,  # strictly opt-in, never forced
    "browser_notifications_enabled": True,
    "desktop_notch_enabled": True,
    "telegram_delivery_enabled": True,
    "reduced_motion_override": "system",  # system | always | never
    "severity_attention_overrides": {},
}

NON_ACTIONABLE_STATES = frozenset({"draft", "acknowledged", "completed", "cancelled", "expired"})
ACTIVE_ALERT_STATES = frozenset(
    {"due", "notification_pending", "notified", "escalating", "partially_delivered", "delivery_failed"}
)


def classify_reminder_severity(
    reminder: dict[str, Any],
    *,
    now_ms: int | None = None,
) -> tuple[str, bool, int]:
    """
    Classify a canonical reminder into one of the 6 unified severities plus overdue metadata.
    Returns `(severity, is_overdue, overdue_minutes)`.
    """
    ts = now_ms if now_ms is not None else int(time.time() * 1000)
    prio = str(reminder.get("priority") or "normal").strip().lower()
    cat = str(reminder.get("category") or "personal").strip().lower()
    rtype = str(reminder.get("reminder_type") or "one_time").strip().lower()
    state = str(reminder.get("lifecycle_state") or "scheduled").strip().lower()
    sched_ms = reminder.get("scheduled_at_ms")

    is_overdue = False
    overdue_min = 0
    if isinstance(sched_ms, (int, float)) and state not in NON_ACTIONABLE_STATES and state != "snoozed":
        diff_ms = ts - int(sched_ms)
        if diff_ms >= 60_000:
            is_overdue = True
            overdue_min = int(diff_ms // 60_000)

    if state == "draft":
        return "informational", False, 0

    if prio == "critical" or cat == "emergency":
        return "critical", is_overdue, overdue_min
    if rtype == "wake_up" or cat == "wake_up" or bool(reminder.get("allow_phone_call")):
        return ("critical" if state == "escalating" else "urgent"), is_overdue, overdue_min
    if prio == "urgent" or state == "escalating":
        return "urgent", is_overdue, overdue_min
    if prio == "high" or state == "delivery_failed" or (is_overdue and overdue_min >= 15):
        return "high", is_overdue, overdue_min
    if prio == "low":
        return ("normal" if is_overdue else "low"), is_overdue, overdue_min
    return ("high" if is_overdue and overdue_min >= 5 else "normal"), is_overdue, overdue_min


def build_notification_presentation(
    reminder: dict[str, Any],
    *,
    now_ms: int | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build the canonical notification presentation envelope attached to reminders and SSE events.
    """
    ts = now_ms if now_ms is not None else int(time.time() * 1000)
    rid = str(reminder.get("id") or "")
    rev = int(reminder.get("revision") or 1)
    state = str(reminder.get("lifecycle_state") or "scheduled").strip().lower()
    meta = reminder.get("metadata") if isinstance(reminder.get("metadata"), dict) else {}
    dismissed = bool(meta.get("active_notification_dismissed"))

    severity, is_overdue, overdue_min = classify_reminder_severity(reminder, now_ms=ts)
    profile = dict(SEVERITY_PROFILES[severity])

    # Apply optional user severity override cleanly without breaking canonical identity
    if isinstance(settings, dict):
        overrides = settings.get("severity_attention_overrides")
        if isinstance(overrides, dict):
            sev_ov = overrides.get(severity)
            if isinstance(sev_ov, dict):
                if sev_ov.get("motion_profile") in ("none", "fade", "slide", "pulse", "shake_medium", "shake_strong"):
                    profile["motion_profile"] = sev_ov["motion_profile"]
                if isinstance(sev_ov.get("shake_repeats"), int):
                    profile["shake_repeats"] = max(0, min(4, sev_ov["shake_repeats"]))
                if sev_ov.get("sound_cue") in ("none", "soft", "chime", "alert", "urgent"):
                    profile["sound_cue"] = sev_ov["sound_cue"]
        if settings.get("notification_animation_enabled") is False:
            profile["motion_profile"] = "none"
            profile["shake_repeats"] = 0
        elif settings.get("notch_shake_enabled") is False:
            if profile["motion_profile"] in ("shake_medium", "shake_strong"):
                profile["motion_profile"] = "pulse"
            profile["shake_repeats"] = 0
        intensity = str(settings.get("animation_intensity") or "balanced").strip().lower()
        if intensity == "subtle" and profile["shake_repeats"] > 1:
            profile["shake_repeats"] = 1
        elif intensity == "strong" and profile["shake_repeats"] > 0:
            profile["shake_repeats"] = min(4, profile["shake_repeats"] + 1)
        if settings.get("sound_enabled") is False:
            profile["sound_cue"] = "none"

    # Per-reminder validated presentation override (never bypasses safety or critical policy)
    rem_ov = meta.get("presentation_override")
    if isinstance(rem_ov, dict):
        if rem_ov.get("silent") is True:
            profile["sound_cue"] = "none"
        if rem_ov.get("motion_profile") in ("none", "fade", "slide", "pulse", "shake_medium", "shake_strong"):
            profile["motion_profile"] = rem_ov["motion_profile"]
        if isinstance(rem_ov.get("shake_repeats"), int):
            profile["shake_repeats"] = max(0, min(4, rem_ov["shake_repeats"]))
        if rem_ov.get("sound_cue") in ("none", "soft", "chime", "alert", "urgent"):
            profile["sound_cue"] = rem_ov["sound_cue"]

    notif_id = str(meta.get("active_notification_id") or f"notif-{rid}-r{rev}")
    actionable = (state not in NON_ACTIONABLE_STATES) and not dismissed and not bool(reminder.get("muted"))
    available_actions: list[str] = (
        ["done", "ack", "snooze", "reschedule", "dismiss"]
        if actionable
        else []
    )
    if actionable and state == "snoozed":
        available_actions = ["done", "reschedule", "dismiss"]

    if is_overdue:
        if overdue_min >= 60:
            due_label = f"Overdue {overdue_min // 60}h {overdue_min % 60}m"
        else:
            due_label = f"Overdue {overdue_min}m"
    elif state == "snoozed" and reminder.get("snoozed_until_ms"):
        due_label = "Snoozed"
    elif state == "completed":
        due_label = "Completed"
    elif state == "acknowledged":
        due_label = "Acknowledged"
    elif state == "cancelled":
        due_label = "Cancelled"
    elif dismissed:
        due_label = "Dismissed"
    elif state == "due":
        due_label = "Due now"
    else:
        due_label = "Scheduled"

    return {
        "notification_id": notif_id,
        "reminder_id": rid,
        "task_id": reminder.get("task_id"),
        "revision": rev,
        "lifecycle_state": state,
        "delivery_status": str(reminder.get("delivery_status") or "pending"),
        "severity": severity,
        "severity_rank": SEVERITY_RANK[severity],
        "label": profile["label"],
        "attention_level": profile["attention_level"],
        "outline_token": profile["outline_token"],
        "outline_hex": profile["outline_hex"],
        "motion_profile": profile["motion_profile"],
        "shake_repeats": int(profile["shake_repeats"]),
        "animation_duration_ms": int(profile["animation_duration_ms"]),
        "sound_cue": profile["sound_cue"],
        "auto_dismiss_ms": int(profile["auto_dismiss_ms"]),
        "is_overdue": is_overdue,
        "overdue_minutes": overdue_min,
        "due_label": due_label,
        "dismissed": dismissed,
        "dismissed_at_ms": meta.get("dismissed_at_ms"),
        "dismissed_via": meta.get("dismissed_via"),
        "actionable": actionable,
        "available_actions": available_actions,
        "channel_delivery": meta.get("channel_delivery") if isinstance(meta.get("channel_delivery"), dict) else {},
        "last_action": meta.get("last_action"),
        "last_action_at_ms": meta.get("last_action_at_ms"),
        "last_action_via": meta.get("last_action_via"),
    }
