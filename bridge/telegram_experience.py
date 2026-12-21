"""Friday Telegram Command Center — Commands, Persistent Keyboard, Inline Menus & Authorized Callbacks.

Provides a clean, non-spammy Telegram interaction layer backed by
`NotificationIntelligenceEngine`, `PersonalOSEngine`, and `OpsEngine`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hmac
import html as html_lib
import os
import re
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from notification_intelligence import NotificationIntelligenceEngine

BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "menu", "description": "Open Friday Command Center menu"},
    {"command": "today", "description": "Today's briefing, tasks & deadlines"},
    {"command": "reminders", "description": "View & manage canonical reminders"},
    {"command": "remsettings", "description": "Reminder timezone, quiet hours & phone wake-up"},
    {"command": "digest", "description": "Preview or read the latest 12-hour briefing"},
    {"command": "alerts", "description": "View recent critical alerts & suppressed count"},
    {"command": "tasks", "description": "Open Personal OS tasks & reminders"},
    {"command": "weather", "description": "Location & commute weather outlook"},
    {"command": "status", "description": "AOI health, scheduler & notification metrics"},
    {"command": "settings", "description": "Configure digest schedule, categories & quiet hours"},
    {"command": "why", "description": "Explain why the last alert was sent"},
]

_REMINDER_PRIORITY_ICON: dict[str, str] = {
    "critical": "🚨",
    "urgent": "🔔",
    "high": "⏰",
    "normal": "🗓️",
    "low": "📌",
    "informational": "ℹ️",
}


def _fmt_local_time(ts_ms: int | None, tz_name: str = "Asia/Jakarta") -> str:
    if not ts_ms:
        return "Unscheduled"
    try:
        tz = ZoneInfo(tz_name or "Asia/Jakarta")
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("Asia/Jakarta")
    dt = datetime.fromtimestamp(int(ts_ms) / 1000, tz=timezone.utc).astimezone(tz)
    return dt.strftime("%d %b %H:%M %Z")


def format_reminder_telegram_message(
    reminder: dict[str, Any],
    *,
    escalation_step_idx: int = 0,
    state_note: str | None = None,
) -> str:
    """Render a clean, conversational HTML reminder message for Telegram without noisy raw telemetry."""
    title = html_lib.escape(str(reminder.get("title") or "Reminder"))
    desc = html_lib.escape(str(reminder.get("description") or "").strip()[:300])
    pres = reminder.get("notification_presentation") if isinstance(reminder.get("notification_presentation"), dict) else {}
    sev = str(pres.get("severity") or reminder.get("priority") or "normal").lower()
    cat = str(reminder.get("category") or "personal").replace("_", " ").title()
    tz_name = str(reminder.get("timezone") or "Asia/Jakarta")
    when_lbl = _fmt_local_time(reminder.get("scheduled_at_ms"), tz_name)
    icon = _REMINDER_PRIORITY_ICON.get(sev, "⏰")
    sev_tag = f" · {sev.upper()}" if sev in ("high", "urgent", "critical") else ""
    overdue_tag = f" · {html_lib.escape(str(pres.get('due_label')))}" if pres.get("is_overdue") and pres.get("due_label") else ""

    header = f"{icon} <b>{title}</b>"
    if escalation_step_idx > 0:
        header = f"🔔 <b>Follow-up (Step {escalation_step_idx + 1}) · {title}</b>"

    lines = [header, f"<i>{html_lib.escape(cat)}{sev_tag} · {html_lib.escape(when_lbl)}{overdue_tag}</i>"]
    if desc and desc.lower() != str(reminder.get("title") or "").strip().lower():
        lines.append(desc)
    if reminder.get("rrule"):
        lines.append(f"<i>Repeats: {html_lib.escape(str(reminder['rrule']))}</i>")
    if state_note:
        lines.append("")
        lines.append(state_note)
    return "\n".join(lines)


def build_reminder_inline_keyboard(
    reminder_id: str,
    *,
    default_snooze_min: int = 15,
    revision: int | None = None,
) -> dict[str, Any]:
    """Build canonical revision-stamped `aoirem:` inline buttons matching the OpenClaw Telegram handler."""
    sn = max(5, min(120, int(default_snooze_min or 15)))
    sn2 = 30 if sn != 30 else 60
    rev_sfx = f":r{int(revision)}" if isinstance(revision, int) and revision >= 1 else ""
    return {
        "inline_keyboard": [
            [
                {"text": "✓ Ack", "callback_data": f"aoirem:ack:{reminder_id}{rev_sfx}"},
                {"text": f"⏰ +{sn}m", "callback_data": f"aoirem:snooze:{reminder_id}:{sn}{rev_sfx}"},
                {"text": f"⏰ +{sn2}m", "callback_data": f"aoirem:snooze:{reminder_id}:{sn2}{rev_sfx}"},
            ],
            [
                {"text": "✅ Done", "callback_data": f"aoirem:done:{reminder_id}{rev_sfx}"},
                {"text": "Dismiss", "callback_data": f"aoirem:dismiss:{reminder_id}{rev_sfx}"},
                {"text": "✕ Cancel", "callback_data": f"aoirem:cancel:{reminder_id}{rev_sfx}"},
            ],
        ]
    }


def _parse_revision_token(token: str | None) -> int | None:
    if not token:
        return None
    m = re.fullmatch(r"r([1-9]\d{0,8})", str(token).strip())
    return int(m.group(1)) if m else None


def sync_telegram_message_state(
    reminder: dict[str, Any],
    *,
    edit_fn: Callable[[int | str, str, dict[str, Any] | None], dict[str, Any]],
    source_interface: str | None = None,
    event_type: str | None = None,
) -> dict[str, Any]:
    """
    Update an already-sent Telegram reminder message in place whenever the reminder is
    acknowledged, dismissed, snoozed, rescheduled, updated, completed, or cancelled from
    ANY interface (Web, Desktop, Chat, Telegram).
    """
    meta = reminder.get("metadata") if isinstance(reminder.get("metadata"), dict) else {}
    msg_id = meta.get("telegram_message_id")
    if not msg_id:
        return {"ok": False, "skipped": "no_telegram_message_id"}

    state = str(reminder.get("lifecycle_state") or "").lower()
    ev_norm = str(event_type or "").lower()
    tz_name = str(reminder.get("timezone") or "Asia/Jakarta")
    via = (
        source_interface
        or meta.get("last_action_via")
        or reminder.get("acknowledged_via")
        or reminder.get("source_interface")
        or "AOI"
    ).replace("_", " ").title()
    now_lbl = _fmt_local_time(int(reminder.get("updated_at_ms") or 0) or None, tz_name)
    rev = int(reminder.get("revision") or 1) if reminder.get("revision") else None
    dismissed = bool(meta.get("active_notification_dismissed"))

    if state == "acknowledged" or ev_norm == "acknowledged":
        note = f"✅ <b>Acknowledged</b> via {html_lib.escape(via)} · {html_lib.escape(now_lbl)}"
        markup: dict[str, Any] | None = {"inline_keyboard": []}
    elif state == "completed" or ev_norm == "completed":
        note = f"✅ <b>Completed</b> via {html_lib.escape(via)} · {html_lib.escape(now_lbl)}"
        markup = {"inline_keyboard": []}
    elif state == "cancelled" or ev_norm == "cancelled":
        note = f"✕ <b>Cancelled</b> via {html_lib.escape(via)} · {html_lib.escape(now_lbl)}"
        markup = {"inline_keyboard": []}
    elif ev_norm == "dismissed" or (dismissed and state not in ("snoozed", "scheduled")):
        note = f"🔕 <b>Dismissed</b> via {html_lib.escape(via)} · {html_lib.escape(now_lbl)}"
        markup = {"inline_keyboard": []}
    elif state == "snoozed" or ev_norm == "snoozed":
        until_lbl = _fmt_local_time(reminder.get("snoozed_until_ms") or reminder.get("scheduled_at_ms"), tz_name)
        note = f"⏰ <b>Snoozed</b> via {html_lib.escape(via)} until {html_lib.escape(until_lbl)}"
        markup = build_reminder_inline_keyboard(str(reminder["id"]), revision=rev)
    elif ev_norm in ("rescheduled", "updated"):
        when_lbl = _fmt_local_time(reminder.get("scheduled_at_ms"), tz_name)
        label_word = "Rescheduled" if ev_norm == "rescheduled" else "Updated"
        note = f"🗓️ <b>{label_word}</b> via {html_lib.escape(via)} · {html_lib.escape(when_lbl)}"
        markup = (
            {"inline_keyboard": []}
            if state in ("acknowledged", "completed", "cancelled", "expired") or dismissed
            else build_reminder_inline_keyboard(str(reminder["id"]), revision=rev)
        )
    else:
        return {"ok": False, "skipped": f"non_sync_state:{state}"}

    step_idx = int(meta.get("telegram_last_step_idx") or 0)
    text = format_reminder_telegram_message(reminder, escalation_step_idx=step_idx, state_note=note)
    return edit_fn(msg_id, text, markup)


def build_persistent_reply_keyboard() -> dict[str, Any]:
    """Compact 2x3 persistent reply keyboard that never consumes the whole screen."""
    return {
        "keyboard": [
            [{"text": "Today"}, {"text": "Latest Digest"}, {"text": "Tasks"}],
            [{"text": "Weather"}, {"text": "Settings"}, {"text": "System"}],
        ],
        "resize_keyboard": True,
        "is_persistent": True,
    }


def build_main_menu_inline() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "Friday Chat", "callback_data": "menu:friday"},
                {"text": "Personal OS", "callback_data": "menu:pos"},
            ],
            [
                {"text": "Intelligence & Digest", "callback_data": "menu:intel"},
                {"text": "Automation & Briefings", "callback_data": "menu:auto"},
            ],
            [
                {"text": "System Health", "callback_data": "menu:system"},
                {"text": "Notification Settings", "callback_data": "menu:settings"},
            ],
        ]
    }


class TelegramExperienceEngine:
    """Authorized command & callback dispatcher for Friday on Telegram."""

    def __init__(
        self,
        *,
        notif_engine: NotificationIntelligenceEngine,
        owner_chat_id: str | None = None,
        reminder_service: Any | None = None,
    ) -> None:
        self.notif = notif_engine
        self.reminders = reminder_service
        self._explicit_owner_chat_id = (owner_chat_id or "").strip()

    def _allowed_owner_id(self) -> str:
        return self._explicit_owner_chat_id or os.getenv("TELEGRAM_CHAT_ID", "").strip()

    def is_authorized(self, sender_id: str | int | None) -> bool:
        expected = self._allowed_owner_id()
        if not expected:
            return False
        return hmac.compare_digest(str(sender_id or "").strip(), expected)

    def handle_command(
        self,
        command: str,
        *,
        sender_id: str | int | None,
        args: str = "",
    ) -> dict[str, Any]:
        if not self.is_authorized(sender_id):
            return {
                "ok": False,
                "authorized": False,
                "error": "unauthorized_telegram_sender",
                "text": "Unauthorized sender. Only the verified AOI owner can control Friday.",
            }

        cmd = str(command or "").strip().lower().lstrip("/").split("@", 1)[0]
        # Map reply-keyboard button labels to canonical commands
        label_map = {
            "today": "today",
            "latest digest": "digest",
            "tasks": "tasks",
            "weather": "weather",
            "settings": "settings",
            "system": "status",
        }
        cmd = label_map.get(cmd, cmd)

        if cmd in {"start", "menu"}:
            status = self.notif.get_observability_status()
            nxt = status["next_briefing"]
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    "<b>FRIDAY · COMMAND CENTER</b>\n"
                    f"Mode: <code>{html_lib.escape(str(status['mode']))}</code> · "
                    f"Pending digest: <b>{status['pending_digest_events']}</b> · "
                    f"Next: <b>{html_lib.escape(str(nxt.get('next_at_human') or 'Disabled'))}</b>\n\n"
                    "Pilih kategori di bawah atau langsung chat seperti biasa."
                ),
                "reply_markup": build_main_menu_inline(),
                "persistent_keyboard": build_persistent_reply_keyboard(),
            }

        if cmd == "digest":
            preview = self.notif.compose_digest(window_label="12-Hour Briefing Preview")
            if preview["empty"]:
                nxt = self.notif.next_briefing_info()
                return {
                    "ok": True,
                    "authorized": True,
                    "text": (
                        "<b>FRIDAY · BRIEFING</b>\n"
                        "Belum ada item baru yang menunggu digest saat ini.\n"
                        f"Jadwal briefing berikutnya: <b>{html_lib.escape(str(nxt.get('next_at_human') or 'Disabled'))}</b>."
                    ),
                    "reply_markup": {
                        "inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]
                    },
                }
            return {
                "ok": True,
                "authorized": True,
                "text": preview["chunks"][0],
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {"text": "Settings", "callback_data": "menu:settings"},
                            {"text": "Back to Menu", "callback_data": "menu:home"},
                        ]
                    ]
                },
            }

        if cmd == "alerts":
            status = self.notif.get_observability_status()
            alerts = status["recent_critical_alerts"]
            if not alerts:
                body = "Tidak ada critical alert dalam 7 hari terakhir."
            else:
                body = "\n".join(
                    f"• <b>[{a['priority']}]</b> {html_lib.escape(a['title'])} — <i>{html_lib.escape(a['status'])}</i>"
                    for a in alerts[:5]
                )
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    f"<b>FRIDAY · CRITICAL ALERTS</b>\n{body}\n\n"
                    f"<i>Suppressed noise (24h): {status['suppressed_24h']}</i>"
                ),
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]
                },
            }

        if cmd == "settings":
            return self._render_settings_menu()

        if cmd == "status":
            st = self.notif.get_observability_status()
            nxt = st["next_briefing"]
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    "<b>FRIDAY · NOTIFICATION &amp; SYSTEM STATUS</b>\n"
                    f"• Mode: <code>{html_lib.escape(str(st['mode']))}</code>\n"
                    f"• Quiet Hours Active: <b>{'Yes' if st['quiet_hours_active'] else 'No'}</b>\n"
                    f"• Pending Digest Items: <b>{st['pending_digest_events']}</b>\n"
                    f"• Suppressed Noise (24h): <b>{st['suppressed_24h']}</b>\n"
                    f"• Avg Events/Day (7d): <b>{st['avg_events_per_day_7d']}</b>\n"
                    f"• Next Briefing: <b>{html_lib.escape(str(nxt.get('next_at_human') or 'Disabled'))}</b>"
                ),
                "reply_markup": {
                    "inline_keyboard": [
                        [
                            {"text": "Configure Settings", "callback_data": "menu:settings"},
                            {"text": "Back to Menu", "callback_data": "menu:home"},
                        ]
                    ]
                },
            }

        if cmd == "weather":
            prefs = self.notif.get_preferences()
            locs = ", ".join(str(l.get("label") or l.get("area")) for l in (prefs.get("locations") or []))
            commute = prefs.get("commute") or {}
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    "<b>FRIDAY · LOCATION &amp; COMMUTE WEATHER</b>\n"
                    f"• Monitored Locations: {html_lib.escape(locs or 'Not configured')}\n"
                    f"• Morning Window: <code>{html_lib.escape(str(commute.get('morning_window', '06:00-08:30')))}</code>\n"
                    f"• Evening Window: <code>{html_lib.escape(str(commute.get('evening_window', '17:00-20:00')))}</code>\n"
                    f"• Flood Alerts: <b>{'Enabled (BMKG/BPBD)' if commute.get('flood_alert_enabled', True) else 'Disabled'}</b>\n"
                    f"• Weekend Commute Alerts: <b>{'On' if commute.get('weekends_enabled') else 'Off'}</b>"
                ),
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]
                },
            }

        if cmd == "why":
            res = self.notif.handle_nl_command("Kenapa tadi lu kirim alert itu?")
            return {"ok": True, "authorized": True, "text": html_lib.escape(res["reply"])}

        if cmd == "reminders":
            return self._render_reminders_list()

        if cmd == "remsettings":
            return self._render_reminder_settings()

        if cmd in {"today", "tasks"}:
            if self.reminders is not None:
                return self._render_reminders_list(heading="FRIDAY · TODAY &amp; ACTIVE REMINDERS")
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    "<b>FRIDAY · PERSONAL OS</b>\n"
                    "Kirim pesan natural seperti:\n"
                    "• <i>\"Apa aja yang harus gw kerjain hari ini?\"</i>\n"
                    "• <i>\"Besok jam 8 pagi ingetin meeting dosen\"</i>\n"
                    "• <i>\"Tandain bayar internet done\"</i>"
                ),
                "reply_markup": {
                    "inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]
                },
            }

        # Fallback: try natural-language notification settings parser
        nl_res = self.notif.handle_nl_command(f"{command} {args}".strip())
        if nl_res.get("ok"):
            return {"ok": True, "authorized": True, "text": html_lib.escape(nl_res["reply"])}

        return {
            "ok": True,
            "authorized": True,
            "text": "Gunakan /menu untuk membuka Command Center atau /settings untuk pengaturan notifikasi.",
            "reply_markup": build_main_menu_inline(),
        }

    def _render_reminders_list(self, heading: str = "FRIDAY · REMINDERS") -> dict[str, Any]:
        if self.reminders is None:
            return {
                "ok": True,
                "authorized": True,
                "text": f"<b>{heading}</b>\nCanonical ReminderService is not attached.",
                "reply_markup": {"inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]},
            }
        listed = self.reminders.list_reminders(view="active", page=1, page_size=25)
        active = list(listed.get("items") or [])[:6]
        if not active:
            return {
                "ok": True,
                "authorized": True,
                "text": (
                    f"<b>{heading}</b>\n"
                    "Tidak ada reminder aktif saat ini.\n"
                    "Kirim pesan seperti: <i>\"Besok jam 7 bangunin gw\"</i>."
                ),
                "reply_markup": {"inline_keyboard": [[{"text": "Back to Menu", "callback_data": "menu:home"}]]},
            }
        lines = [f"<b>{heading}</b>"]
        buttons: list[list[dict[str, str]]] = []
        for rem in active:
            icon = _REMINDER_PRIORITY_ICON.get(str(rem.get("priority") or "normal"), "⏰")
            when_lbl = _fmt_local_time(rem.get("scheduled_at_ms"), str(rem.get("timezone") or "Asia/Jakarta"))
            state = str(rem.get("lifecycle_state") or "scheduled")
            lines.append(
                f"{icon} <b>{html_lib.escape(str(rem.get('title') or 'Reminder'))}</b> — "
                f"{html_lib.escape(when_lbl)} <code>[{html_lib.escape(state)}]</code>"
            )
        first = active[0]
        buttons.append(
            [
                {"text": f"✓ Ack: {str(first['title'])[:16]}", "callback_data": f"aoirem:ack:{first['id']}"},
                {"text": "⏰ +15m", "callback_data": f"aoirem:snooze:{first['id']}:15"},
                {"text": "✅ Done", "callback_data": f"aoirem:done:{first['id']}"},
            ]
        )
        buttons.append([{"text": "Reminder Settings", "callback_data": "rem:settings"}, {"text": "Back to Menu", "callback_data": "menu:home"}])
        return {
            "ok": True,
            "authorized": True,
            "text": "\n".join(lines),
            "reply_markup": {"inline_keyboard": buttons},
        }

    def _render_reminder_settings(self) -> dict[str, Any]:
        if self.reminders is None:
            return self._render_settings_menu()
        s = self.reminders.get_settings()
        qh = s.get("quiet_hours") or {}
        phone_status = (
            f"ON ({html_lib.escape(str(s.get('verified_phone_masked') or 'verified'))})"
            if s.get("phone_call_enabled") and s.get("phone_verified")
            else "OFF (requires opt-in & verification in AOI Web)"
        )
        return {
            "ok": True,
            "authorized": True,
            "text": (
                "<b>FRIDAY · REMINDER SETTINGS</b>\n"
                f"• Timezone: <code>{html_lib.escape(str(s.get('timezone', 'Asia/Jakarta')))}</code>\n"
                f"• Quiet Hours: <b>{'On' if qh.get('enabled') else 'Off'}</b> "
                f"({html_lib.escape(str(qh.get('start', '23:00')))}–{html_lib.escape(str(qh.get('end', '06:00')))})\n"
                f"• Default Channels: <code>{html_lib.escape(', '.join(s.get('default_channels') or []))}</code>\n"
                f"• Default Snooze: <b>{int(s.get('default_snooze_minutes') or 15)}m</b>\n"
                f"• Phone Wake-Up Ring: <b>{phone_status}</b>"
            ),
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {"text": "Reminders List", "callback_data": "rem:list"},
                        {"text": "Back to Menu", "callback_data": "menu:home"},
                    ]
                ]
            },
        }

    def _render_settings_menu(self) -> dict[str, Any]:
        prefs = self.notif.get_preferences()
        qh = prefs.get("quiet_hours") or {}
        briefs = prefs.get("briefings") or {}
        morning = briefs.get("morning") or {}
        evening = briefs.get("evening") or {}
        concise = (prefs.get("personalization") or {}).get("conciseness", "balanced")
        return {
            "ok": True,
            "authorized": True,
            "text": (
                "<b>FRIDAY · NOTIFICATION SETTINGS</b>\n"
                f"• Mode: <code>{html_lib.escape(str(prefs.get('mode')))}</code>\n"
                f"• Morning Briefing: <b>{'On' if morning.get('enabled') else 'Off'}</b> ({html_lib.escape(str(morning.get('time', '06:30')))} WIB)\n"
                f"• Evening Digest: <b>{'On' if evening.get('enabled') else 'Off'}</b> ({html_lib.escape(str(evening.get('time', '18:30')))} WIB)\n"
                f"• Quiet Hours: <b>{'On' if qh.get('enabled') else 'Off'}</b> ({html_lib.escape(str(qh.get('start', '23:00')))}–{html_lib.escape(str(qh.get('end', '06:00')))} WIB)\n"
                f"• Format: <code>{html_lib.escape(str(concise))}</code>\n\n"
                "Tap tombol di bawah atau kirim instruksi natural (contoh: <i>\"Digest malam kirim jam 8\"</i>)."
            ),
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {"text": "Mode: Digest + Critical", "callback_data": "settings:mode:digest_and_critical"},
                        {"text": "Mode: Digest Only", "callback_data": "settings:mode:digest_only"},
                    ],
                    [
                        {"text": "Toggle Quiet Hours", "callback_data": "settings:toggle:quiet_hours"},
                        {"text": "Toggle Evening Digest", "callback_data": "settings:toggle:evening"},
                    ],
                    [
                        {"text": "Compact Digest", "callback_data": "settings:concise:compact"},
                        {"text": "Balanced Digest", "callback_data": "settings:concise:balanced"},
                    ],
                    [
                        {"text": "Categories", "callback_data": "settings:categories"},
                        {"text": "Back to Menu", "callback_data": "menu:home"},
                    ],
                ]
            },
        }

    def handle_callback(
        self,
        callback_data: str,
        *,
        sender_id: str | int | None,
    ) -> dict[str, Any]:
        """Execute an authorized inline keyboard callback cleanly (edit-in-place friendly)."""
        if not self.is_authorized(sender_id):
            return {
                "ok": False,
                "authorized": False,
                "error": "unauthorized_telegram_callback",
                "toast": "Unauthorized action.",
            }

        parts = str(callback_data or "").strip().split(":")
        if not parts:
            return {"ok": False, "authorized": True, "error": "empty_callback"}

        ns = parts[0]
        if ns == "menu":
            target = parts[1] if len(parts) > 1 else "home"
            if target == "home":
                return self.handle_command("menu", sender_id=sender_id)
            if target == "settings":
                return self._render_settings_menu()
            if target == "intel":
                return self.handle_command("digest", sender_id=sender_id)
            if target == "system":
                return self.handle_command("status", sender_id=sender_id)
            if target == "pos":
                return self.handle_command("today", sender_id=sender_id)
            if target == "auto":
                return self._render_settings_menu()
            return self.handle_command("menu", sender_id=sender_id)

        if ns == "settings":
            action = parts[1] if len(parts) > 1 else ""
            val = parts[2] if len(parts) > 2 else ""
            if action == "mode" and val in {"digest_only", "digest_and_critical", "balanced", "custom"}:
                self.notif.update_preferences({"mode": val})
                res = self._render_settings_menu()
                res["toast"] = f"Mode updated: {val}"
                return res
            if action == "toggle" and val == "quiet_hours":
                cur = bool((self.notif.get_preferences().get("quiet_hours") or {}).get("enabled", True))
                self.notif.update_preferences({"quiet_hours": {"enabled": not cur}})
                res = self._render_settings_menu()
                res["toast"] = f"Quiet hours {'enabled' if not cur else 'disabled'}"
                return res
            if action == "toggle" and val == "evening":
                cur = bool(((self.notif.get_preferences().get("briefings") or {}).get("evening") or {}).get("enabled", True))
                self.notif.update_preferences({"briefings": {"evening": {"enabled": not cur}}})
                res = self._render_settings_menu()
                res["toast"] = f"Evening digest {'enabled' if not cur else 'disabled'}"
                return res
            if action == "concise" and val in {"compact", "balanced", "detailed"}:
                self.notif.update_preferences({"personalization": {"conciseness": val}})
                res = self._render_settings_menu()
                res["toast"] = f"Digest style: {val}"
                return res
            if action == "categories":
                cats = self.notif.get_preferences().get("categories") or {}
                lines = [f"• <b>{html_lib.escape(k.replace('_', ' ').title())}</b>: <code>{html_lib.escape(str(v))}</code>" for k, v in sorted(cats.items())]
                return {
                    "ok": True,
                    "authorized": True,
                    "text": "<b>FRIDAY · CATEGORY DELIVERY MODES</b>\n" + "\n".join(lines),
                    "reply_markup": {
                        "inline_keyboard": [
                            [
                                {"text": "Mute Habit Nudges", "callback_data": "cat:set:habit_nudges:silent"},
                                {"text": "AI -> Digest", "callback_data": "cat:set:ai_tech:digest"},
                            ],
                            [{"text": "Back to Settings", "callback_data": "menu:settings"}],
                        ]
                    },
                }

        if ns == "cat" and len(parts) >= 4 and parts[1] == "set":
            cat_name, mode_val = parts[2], parts[3]
            if re.fullmatch(r"[a-z0-9_]{1,40}", cat_name) and mode_val in {"critical_immediate", "digest", "silent", "disabled"}:
                self.notif.update_preferences({"categories": {cat_name: mode_val}})
                res = self.handle_callback("settings:categories", sender_id=sender_id)
                res["toast"] = f"{cat_name} -> {mode_val}"
                return res

        if ns == "alert" and len(parts) >= 3:
            act, ev_id = parts[1], parts[2]
            if act == "ack":
                ack = self.notif.acknowledge_event(ev_id)
                return {
                    "ok": ack["ok"],
                    "authorized": True,
                    "toast": "Alert acknowledged." if ack["ok"] else "Alert not found.",
                    "text": f"Alert <code>{html_lib.escape(ev_id)}</code> ditandai sudah dibaca.",
                }
            if act == "why":
                res = self.notif.handle_nl_command("Kenapa tadi lu kirim alert itu?")
                return {"ok": True, "authorized": True, "text": html_lib.escape(res["reply"])}

        if ns in ("aoirem", "rem"):
            act = parts[1] if len(parts) > 1 else ""
            if act == "list":
                return self._render_reminders_list()
            if act == "settings":
                return self._render_reminder_settings()
            if self.reminders is None:
                return {"ok": False, "authorized": True, "error": "reminder_service_unavailable", "toast": "Reminder service offline."}
            rid = parts[2] if len(parts) > 2 else ""
            if not rid:
                return {"ok": False, "authorized": True, "error": "missing_reminder_id", "toast": "Missing reminder ID."}
            from reminder_service import RevisionConflictError

            # Parse optional revision suffix (aoirem:<act>:<rid>:r<rev> or aoirem:snooze:<rid>:<mins>:r<rev>)
            expected_rev: int | None = None
            mins = 15
            if act == "snooze":
                if len(parts) > 3 and parts[3].isascii() and parts[3].isdigit():
                    mins = max(1, min(10080, int(parts[3])))
                    expected_rev = _parse_revision_token(parts[4]) if len(parts) > 4 else None
                else:
                    expected_rev = _parse_revision_token(parts[3]) if len(parts) > 3 else None
            else:
                expected_rev = _parse_revision_token(parts[3]) if len(parts) > 3 else None

            try:
                if act == "ack":
                    res = self.reminders.acknowledge_reminder(rid, via="telegram", expected_revision=expected_rev)
                    rem = res["reminder"]
                    return {
                        "ok": True,
                        "authorized": True,
                        "toast": "Reminder acknowledged." if not res.get("already_resolved") else "Already resolved.",
                        "text": format_reminder_telegram_message(
                            rem,
                            state_note="✅ <b>Acknowledged</b> via Telegram",
                        ),
                        "reply_markup": {"inline_keyboard": []},
                    }
                if act == "dismiss":
                    res = self.reminders.dismiss_reminder(rid, via="telegram", expected_revision=expected_rev)
                    rem = res["reminder"]
                    return {
                        "ok": True,
                        "authorized": True,
                        "toast": "Notification dismissed.",
                        "text": format_reminder_telegram_message(
                            rem,
                            state_note="🔕 <b>Dismissed</b> via Telegram",
                        ),
                        "reply_markup": {"inline_keyboard": []},
                    }
                if act == "snooze":
                    res = self.reminders.snooze_reminder(
                        rid,
                        minutes=mins,
                        source_interface="telegram",
                        expected_revision=expected_rev,
                    )
                    rem = res["reminder"]
                    until_lbl = _fmt_local_time(rem.get("snoozed_until_ms") or rem.get("scheduled_at_ms"), str(rem.get("timezone") or "Asia/Jakarta"))
                    return {
                        "ok": True,
                        "authorized": True,
                        "toast": f"Snoozed +{mins}m.",
                        "text": format_reminder_telegram_message(
                            rem,
                            state_note=f"⏰ <b>Snoozed +{mins}m</b> until {html_lib.escape(until_lbl)}",
                        ),
                        "reply_markup": build_reminder_inline_keyboard(rid, revision=int(rem.get("revision") or 1)),
                    }
                if act in ("done", "complete"):
                    res = self.reminders.complete_reminder(
                        rid,
                        source_interface="telegram",
                        expected_revision=expected_rev,
                    )
                    rem = res["reminder"]
                    return {
                        "ok": True,
                        "authorized": True,
                        "toast": "Reminder completed." if not res.get("already_resolved") else "Already completed.",
                        "text": format_reminder_telegram_message(
                            rem,
                            state_note="✅ <b>Completed</b> via Telegram",
                        ),
                        "reply_markup": {"inline_keyboard": []},
                    }
                if act == "cancel":
                    res = self.reminders.cancel_reminder(
                        rid,
                        source_interface="telegram",
                        expected_revision=expected_rev,
                    )
                    rem = res["reminder"]
                    return {
                        "ok": True,
                        "authorized": True,
                        "toast": "Reminder cancelled." if not res.get("already_resolved") else "Already cancelled.",
                        "text": format_reminder_telegram_message(
                            rem,
                            state_note="✕ <b>Cancelled</b> via Telegram",
                        ),
                        "reply_markup": {"inline_keyboard": []},
                    }
            except RevisionConflictError as exc:
                cur = exc.current
                cur_state = str(cur.get("lifecycle_state") or "").lower()
                cur_meta = cur.get("metadata") if isinstance(cur.get("metadata"), dict) else {}
                cur_dismissed = bool(cur_meta.get("active_notification_dismissed"))
                still_active = cur_state not in ("acknowledged", "completed", "cancelled", "expired") and not cur_dismissed
                return {
                    "ok": False,
                    "authorized": True,
                    "stale": True,
                    "error": "revision_conflict",
                    "toast": f"Already updated ({cur_state or 'stale'}).",
                    "text": format_reminder_telegram_message(
                        cur,
                        state_note=f"ℹ️ <b>Already updated</b> — status is now <code>{html_lib.escape(cur_state)}</code> (rev {cur.get('revision')}).",
                    ),
                    "reply_markup": (
                        build_reminder_inline_keyboard(rid, revision=int(cur.get("revision") or 1))
                        if still_active
                        else {"inline_keyboard": []}
                    ),
                }
            except KeyError:
                return {"ok": False, "authorized": True, "error": f"reminder_not_found:{rid}", "toast": "Reminder not found."}
            except ValueError as exc:
                return {"ok": False, "authorized": True, "error": str(exc), "toast": "Action not allowed for this reminder."}

        if ns == "digest":
            act = parts[1] if len(parts) > 1 else ""
            if act == "read":
                return {"ok": True, "authorized": True, "toast": "Digest marked as read."}
            if act == "next":
                nxt = self.notif.next_briefing_info()
                return {
                    "ok": True,
                    "authorized": True,
                    "toast": f"Next: {nxt.get('next_at_human') or 'Disabled'}",
                    "text": f"Digest berikutnya: <b>{html_lib.escape(str(nxt.get('label')))}</b> ({html_lib.escape(str(nxt.get('next_at_human') or 'Disabled'))}).",
                }

        return {"ok": False, "authorized": True, "error": f"unknown_callback:{callback_data}"}
