"""Friday Telegram Command Center — Commands, Persistent Keyboard, Inline Menus & Authorized Callbacks.

Provides a clean, non-spammy Telegram interaction layer backed by
`NotificationIntelligenceEngine`, `PersonalOSEngine`, and `OpsEngine`.
"""

from __future__ import annotations

import html as html_lib
import os
from typing import Any

from notification_intelligence import NotificationIntelligenceEngine

BOT_COMMANDS: list[dict[str, str]] = [
    {"command": "menu", "description": "Open Friday Command Center menu"},
    {"command": "today", "description": "Today's briefing, tasks & deadlines"},
    {"command": "digest", "description": "Preview or read the latest 12-hour briefing"},
    {"command": "alerts", "description": "View recent critical alerts & suppressed count"},
    {"command": "tasks", "description": "Open Personal OS tasks & reminders"},
    {"command": "weather", "description": "Location & commute weather outlook"},
    {"command": "status", "description": "AOI health, scheduler & notification metrics"},
    {"command": "settings", "description": "Configure digest schedule, categories & quiet hours"},
    {"command": "why", "description": "Explain why the last alert was sent"},
]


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
    ) -> None:
        self.notif = notif_engine
        self._explicit_owner_chat_id = (owner_chat_id or "").strip()

    def _allowed_owner_id(self) -> str:
        return self._explicit_owner_chat_id or os.getenv("TELEGRAM_CHAT_ID", "").strip()

    def is_authorized(self, sender_id: str | int | None) -> bool:
        expected = self._allowed_owner_id()
        if not expected:
            return False
        return str(sender_id or "").strip() == expected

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

        if cmd in {"today", "tasks"}:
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
            if mode_val in {"critical_immediate", "digest", "silent", "disabled"}:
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
