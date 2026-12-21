"""
Phase C — Advanced Natural-Language Reminder Intelligence (`reminder_nlp.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Composes `nlp_engine.extract_structured_intent`, `task_intelligence.resolve_temporal_expression`,
and `PendingClarificationManager` on top of the canonical `ReminderService`.

Guarantees:
- Understands Indonesian, English, and natural ID-EN code-switching.
- Supports multi-reminder sentences, relative/absolute dates & times, IANA timezones,
  multi-day/interval recurrence, multiple pre-event offsets, conditional reminders,
  contextual references ("yang tadi", "reminder makan siang"), and lifecycle commands
  (create, reschedule, snooze, ack, complete, cancel, mute).
- Never silently invents missing dates/times; returns concise clarification questions
  and persists pending thread state for multi-turn slot filling.
- Respects phone-call opt-in boundaries: surfaces explicit warning if a user asks to
  ring their phone while global phone calling is still disabled or unverified.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from nlp_engine import (
    DEFAULT_TZ,
    PendingClarificationManager,
    extract_structured_intent,
    normalize_conversational_text,
)
from persistent_scheduler import normalize_rrule_string
from reminder_service import ReminderService
from task_intelligence import resolve_temporal_expression

_CATEGORY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wake_up", re.compile(r"\b(bangun(?:in|kan)?|wake\s+(?:me\s+)?up|alarm\s+bangun)\b", re.I)),
    ("emergency", re.compile(r"\b(darurat|emergency|critical|kritis|urgent\s+banget)\b", re.I)),
    ("finance", re.compile(r"\b(bayar|tagihan|listrik|wifi|internet|kos|kost|sewa|cicilan|transfer|invoice|bill|rent|gaji|pajak)\b", re.I)),
    ("academic", re.compile(r"\b(kuliah|kelas|dosen|skripsi|tugas|ujian|uts|uas|kampus|kulon|undira|assignment|thesis|lecture|study|belajar)\b", re.I)),
    ("health_habits", re.compile(r"\b(minum\s+obat|vitamin|olahraga|gym|lari|workout|tidur|minum\s+air|dokter|dentist|cek\s+kesehatan|meds)\b", re.I)),
    ("travel_commute", re.compile(r"\b(berangkat|pulang|cuaca|weather|kereta|pesawat|flight|bandara|stasiun|commute|macet|ojol)\b", re.I)),
    ("appointments", re.compile(r"\b(meeting|rapat|ketemu(?:an)?|appointment|interview|call\s+with|konsultasi|jadwal\s+dokter)\b", re.I)),
    ("deadlines", re.compile(r"\b(deadline|kumpul(?:in|kan)?|submit|pengumpulan|batas\s+waktu|due\s+date)\b", re.I)),
    ("work", re.compile(r"\b(deploy|vps|server|client|sprint|standup|project|kantor|office|kerja|laporan|report|prs?|review)\b", re.I)),
)

_PREVIOUS_REF_RE = re.compile(
    r"\b(yang\s+tadi(?:\s+gw\s+buat)?|tadi\s+gw\s+buat|yang\s+barusan|barusan|terakhir|sebelumnya|itu|that\s+one|last\s+one|previous)\b",
    re.I,
)

_PRIORITY_URGENT_RE = re.compile(
    r"\b(urgent|penting\s+banget|asap|harus\s+banget|critical|darurat|ring\s+(?:hp|phone))\b",
    re.I,
)
_PRIORITY_HIGH_RE = re.compile(
    r"\b(penting|prioritas\s+tinggi|high\s+priority|deadline|ujian|bayar|tagihan|meeting|rapat)\b",
    re.I,
)
_PRIORITY_LOW_RE = re.compile(
    r"\b(santai|low\s+priority|kapan-kapan|gak\s+buru-buru|opsional)\b",
    re.I,
)

_STOPWORDS = frozenset(
    {
        "reminder", "pengingat", "ingetin", "ingatkan", "remind", "cancel", "batal", "batalin",
        "batalkan", "hapus", "delete", "remove", "reschedule", "pindah", "pindahin", "pindahkan",
        "geser", "ubah", "ganti", "undur", "snooze", "tunda", "complete", "selesai", "selesaikan",
        "ack", "acknowledge", "yang", "tadi", "gw", "gua", "aku", "saya", "buat", "untuk", "jadi",
        "ke", "jam", "pukul", "at", "to", "the", "my", "me", "lagi", "menit", "minutes", "min",
        "pagi", "siang", "sore", "malam", "besok", "hari", "ini", "tomorrow", "today", "sudah", "udah",
        "done", "kelar", "mark", "as", "itu", "nya",
        "kalau", "kalo", "jika", "if", "belum", "jangan", "bukan", "misscall", "miscall", "missed",
        "call", "ring", "hp", "hape", "phone", "telepon", "telpon", "sekali", "coba", "tolong",
        "senin", "selasa", "rabu", "kamis", "jumat", "sabtu", "minggu",
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    }
)


def _infer_reminder_category(text: str, *, fallback: str = "personal") -> str:
    for cat, pat in _CATEGORY_RULES:
        if pat.search(text or ""):
            return cat
    return fallback


def _infer_reminder_priority(text: str, *, category: str = "personal", allow_phone_call: bool = False) -> str:
    if allow_phone_call or category == "wake_up":
        return "urgent"
    if category == "emergency":
        return "critical"
    if _PRIORITY_URGENT_RE.search(text or ""):
        return "urgent"
    if _PRIORITY_HIGH_RE.search(text or "") or category in ("deadlines", "finance", "appointments"):
        return "high"
    if _PRIORITY_LOW_RE.search(text or ""):
        return "low"
    return "normal"


def _resolve_tz_obj(tz_name: str | None) -> tuple[str, Any]:
    name = (tz_name or "").strip() or "Asia/Jakarta"
    try:
        return name, ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return "Asia/Jakarta", DEFAULT_TZ


def _extract_target_keywords(raw: str) -> list[str]:
    cleaned = re.sub(r"\b(?:jam|pukul|at)\s+\d{1,2}(?:[:.]\d{2})?\b", " ", raw or "", flags=re.I)
    cleaned = re.sub(r"\b\d+\s*(?:menit|mins?|minutes?|jam|hours?)\b", " ", cleaned, flags=re.I)
    tokens = re.findall(r"[a-zA-Z0-9]{2,}", cleaned.lower())
    return [t for t in tokens if t not in _STOPWORDS]


def _clean_conditional_title(then_text: str, when_text: str) -> str:
    t = (then_text or "").strip(" .!?")
    t = re.sub(
        r"^(?:tolong\s+|please\s+|coba\s+)?(?:ingetin|ingatkan|remind(?:\s+me)?|kasih\s+notif(?:ikasi)?\s+lagi)\s*"
        r"(?:gw\s+|gua\s+|aku\s+|saya\s+)?(?:buat\s+|untuk\s+|to\s+|lagi\s+)?",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(r"\b(?:sejam\s+kemudian|1\s+jam\s+kemudian|\d+\s*(?:menit|jam)\s+(?:kemudian|lagi))\b", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.-")
    if not t or t.lower() in ("lagi", "again", "ingetin", "notif"):
        w = re.sub(r"\b(?:besok|hari\s+ini|jam\s+\d{1,2}(?:[:.]\d{2})?|pagi|siang|sore|malam)\b", "", when_text or "", flags=re.I)
        w = re.sub(r"\s+", " ", w).strip(" ,.-")
        t = f"Cek: {w}" if w else "Follow-up reminder"
    return t[0].upper() + t[1:]


class ReminderNLPService:
    """Natural-language parser, resolver, and executor for canonical AOI reminders."""

    def __init__(
        self,
        reminder_service: ReminderService,
        *,
        proactive_engine: Any | None = None,
        context_resolver: Any | None = None,
        clarification_ttl_seconds: int = 600,
    ) -> None:
        self.reminder_service = reminder_service
        self.proactive_engine = proactive_engine
        self.context_resolver = context_resolver
        self._clarifications = PendingClarificationManager(
            ttl_seconds=clarification_ttl_seconds,
            connect_fn=reminder_service._connect,
            lock=reminder_service._lock,
        )
        self._last_thread_reminder: dict[str, str] = {}

    def _scope_thread(self, thread_id: str | None) -> str:
        return f"rem_nl:{thread_id or 'default'}"

    def _find_matching_reminders(
        self,
        raw_text: str,
        *,
        thread_id: str | None = None,
        ref_now: datetime | None = None,
        tz_obj: Any = DEFAULT_TZ,
        allow_time_window: bool = False,
    ) -> list[dict[str, Any]]:
        listed = self.reminder_service.list_reminders(view="active", page=1, page_size=100)
        active_items: list[dict[str, Any]] = list(listed.get("items") or [])
        if not active_items:
            return []

        # 1. Contextual "yang tadi" / "previous" -> thread's last created reminder or newest active reminder
        if _PREVIOUS_REF_RE.search(raw_text or ""):
            if thread_id and thread_id in self._last_thread_reminder:
                target_id = self._last_thread_reminder[thread_id]
                for it in active_items:
                    if it.get("id") == target_id:
                        return [it]
            if thread_id:
                thread_matches = [it for it in active_items if it.get("thread_id") == thread_id]
                if thread_matches:
                    thread_matches.sort(key=lambda r: int(r.get("created_at_ms") or 0), reverse=True)
                    return [thread_matches[0]]
            newest = sorted(active_items, key=lambda r: int(r.get("created_at_ms") or 0), reverse=True)
            return [newest[0]]

        # 2. Keyword overlap against active reminder titles — return ALL tied top matches to avoid silent wrong-target mutations!
        keywords = _extract_target_keywords(raw_text)
        if keywords:
            scored: list[tuple[int, int, dict[str, Any]]] = []
            for it in active_items:
                hay = f"{it.get('title', '')} {it.get('description', '')}".lower()
                hits = sum(1 for kw in keywords if kw in hay)
                if hits > 0:
                    scored.append((hits, int(it.get("updated_at_ms") or 0), it))
            if scored:
                scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
                best_hits = scored[0][0]
                return [item for hits, _upd, item in scored if hits == best_hits]
            # Explicit keywords were supplied (e.g. "kelas") but matched nothing — do NOT blindly pick an unrelated reminder
            return []

        # 3. Time-window matching when user gave a time scope without keywords (e.g. "Jangan ingetin gw malam ini.")
        if allow_time_window and ref_now is not None and re.search(r"\b(malam\s+ini|tonight|hari\s+ini|today|besok|tomorrow)\b", raw_text or "", re.I):
            local_now = ref_now.astimezone(tz_obj)
            low = (raw_text or "").lower()
            if "malam ini" in low or "tonight" in low:
                win_start = local_now.replace(hour=18, minute=0, second=0, microsecond=0)
                win_end = local_now.replace(hour=23, minute=59, second=59, microsecond=999000)
            elif "besok" in low or "tomorrow" in low:
                nxt = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
                from datetime import timedelta as _td
                win_start = nxt + _td(days=1)
                win_end = win_start + _td(days=1) - _td(milliseconds=1)
            else:
                win_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
                win_end = local_now.replace(hour=23, minute=59, second=59, microsecond=999000)
            s_ms = int(win_start.astimezone(timezone.utc).timestamp() * 1000)
            e_ms = int(win_end.astimezone(timezone.utc).timestamp() * 1000)
            windowed = [
                it for it in active_items
                if it.get("scheduled_at_ms") is not None and s_ms <= int(it["scheduled_at_ms"]) <= e_ms
            ]
            return windowed

        # 4. Fallback to thread's most recent reminder when phrasing is purely contextual (e.g. "Besok jangan, pindahin ke Jumat.")
        if thread_id and thread_id in self._last_thread_reminder:
            tid = self._last_thread_reminder[thread_id]
            for it in active_items:
                if it.get("id") == tid:
                    return [it]
        if thread_id:
            thread_matches = [it for it in active_items if it.get("thread_id") == thread_id]
            if len(thread_matches) == 1:
                return thread_matches
        return []

    def _find_matching_upcoming_events(self, text: str, *, now_ms: int) -> list[dict[str, Any]]:
        keywords = _extract_target_keywords(text)
        if not keywords:
            return []

        matches: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, int]] = set()

        # Check ProactiveEngine calendar events if available (no invalid limit kwarg!)
        if self.proactive_engine is not None and hasattr(self.proactive_engine, "list_calendar_events"):
            try:
                events = self.proactive_engine.list_calendar_events() or []
                for ev in events:
                    hay = f"{ev.get('title', '')} {ev.get('description', '')} {ev.get('notes', '')}".lower()
                    if any(kw in hay for kw in keywords):
                        start_iso = ev.get("start_iso") or ev.get("start_time")
                        if start_iso:
                            dt = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00"))
                            ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                            if ms >= now_ms - 60_000:
                                key = (str(ev.get("title") or "").lower(), ms)
                                if key not in seen_keys:
                                    seen_keys.add(key)
                                    matches.append({"event_id": ev.get("id"), "title": ev.get("title"), "start_ms": ms})
            except Exception:
                pass

        # Fallback: check existing active reminders that look like the target event
        listed = self.reminder_service.list_reminders(view="active", page=1, page_size=100)
        for it in listed.get("items") or []:
            hay = str(it.get("title") or "").lower()
            if any(kw in hay for kw in keywords) and int(it.get("scheduled_at_ms") or 0) >= now_ms:
                ms = int(it["scheduled_at_ms"])
                key = (hay, ms)
                if key not in seen_keys:
                    seen_keys.add(key)
                    matches.append(
                        {
                            "event_id": it.get("event_id"),
                            "title": it.get("title"),
                            "start_ms": ms,
                        }
                    )
        return matches

    def _build_plans_from_extraction(
        self,
        ext: dict[str, Any],
        *,
        raw_text: str,
        thread_id: str | None,
        tz_name: str,
        tz_obj: Any,
        ref_now: datetime,
        source_interface: str,
    ) -> dict[str, Any]:
        intents: list[str] = list(ext.get("intents") or ["CONVERSATION"])
        clarifications: list[dict[str, Any]] = list(ext.get("clarification_requests") or [])
        settings = self.reminder_service.get_settings()
        phone_enabled = bool(settings.get("phone_call_enabled") and settings.get("phone_verified"))
        now_ms = int(ref_now.astimezone(timezone.utc).timestamp() * 1000)
        plans: list[dict[str, Any]] = []
        phone_call_warning: str | None = None

        # Non-mutating or conversational intents
        if intents == ["NO_OP_NEGATED"] or intents == ["NO_OP_HYPOTHETICAL"] or intents == ["CONVERSATION"]:
            return {
                "ok": True,
                "intents": intents,
                "plans": [],
                "needs_clarification": False,
                "clarification_requests": [],
                "confidence": float(ext.get("overall_confidence") or 0.0),
                "extraction": ext,
                "phone_call_warning": None,
                "conversational_preview": "No reminder changes detected.",
            }

        # Lifecycle mutations targeting an existing canonical reminder
        lifecycle_map = {
            "CANCEL_REMINDER": "cancel",
            "COMPLETE_REMINDER": "complete",
            "ACK_REMINDER": "ack",
            "SNOOZE_REMINDER": "snooze",
            "RESCHEDULE_REMINDER": "reschedule",
            "RESCHEDULE_TASK": "reschedule",
            "MUTE_REMINDER": "mute",
            "UPDATE_REMINDER_ESCALATION": "attach_phone_escalation",
        }
        primary_intent = intents[0]
        if primary_intent in lifecycle_map:
            action = lifecycle_map[primary_intent]
            matches = self._find_matching_reminders(
                raw_text,
                thread_id=thread_id,
                ref_now=ref_now,
                tz_obj=tz_obj,
                allow_time_window=(action == "mute"),
            )
            if not matches:
                q_missing = (
                    "Tidak ada reminder aktif pada waktu tersebut. Reminder mana yang mau dimute?"
                    if action == "mute" and re.search(r"\b(malam\s+ini|tonight|hari\s+ini|today|besok)\b", raw_text or "", re.I)
                    else "Reminder mana yang mau diubah? Sebutkan judulnya ya."
                )
                clarifications.append({"field": "target", "question": q_missing})
            elif len(matches) > 1:
                cand_list = ", ".join(f"'{m['title']}'" for m in matches[:4])
                clarifications.append(
                    {
                        "field": "target",
                        "question": f"Ada beberapa reminder yang cocok ({cand_list}). Yang mana yang mau diubah?",
                        "candidates": [
                            {"id": m["id"], "title": m["title"], "scheduled_at_iso": m.get("scheduled_at_iso")}
                            for m in matches[:5]
                        ],
                    }
                )
            else:
                target = matches[0]
                ap = (ext.get("action_plan") or [{}])[0]
                plan: dict[str, Any] = {
                    "action": action,
                    "reminder_id": target["id"],
                    "title": target["title"],
                    "expected_revision": target.get("revision"),
                    "confidence": float(ext.get("overall_confidence") or 0.9),
                }
                if action == "snooze":
                    plan["minutes"] = int(ap.get("minutes") or settings.get("default_snooze_minutes") or 15)
                    if ap.get("until_ms"):
                        plan["until_ms"] = int(ap["until_ms"])
                elif action == "reschedule":
                    due_ms = ap.get("due_at_ms")
                    if due_ms:
                        if target.get("scheduled_at_ms"):
                            orig_dt = datetime.fromtimestamp(int(target["scheduled_at_ms"]) / 1000, tz=timezone.utc).astimezone(tz_obj)
                            new_dt = datetime.fromtimestamp(int(due_ms) / 1000, tz=timezone.utc).astimezone(tz_obj)
                            # Preserve original clock when user only gave a new date ("pindahin ke Jumat")
                            if ap.get("has_date") and not ap.get("has_time"):
                                due_ms = int(
                                    new_dt.replace(
                                        hour=orig_dt.hour,
                                        minute=orig_dt.minute,
                                        second=0,
                                        microsecond=0,
                                    ).astimezone(timezone.utc).timestamp() * 1000
                                )
                            # Preserve original date when user only gave a new clock time ("geser yang tadi ke jam 8 pagi")
                            elif ap.get("has_time") and not ap.get("has_date") and orig_dt.date() >= ref_now.astimezone(tz_obj).date():
                                cand_dt = orig_dt.replace(
                                    hour=new_dt.hour,
                                    minute=new_dt.minute,
                                    second=0,
                                    microsecond=0,
                                )
                                if cand_dt > ref_now.astimezone(tz_obj):
                                    due_ms = int(cand_dt.astimezone(timezone.utc).timestamp() * 1000)
                        plan["scheduled_at_ms"] = int(due_ms)
                        plan["scheduled_local_iso"] = datetime.fromtimestamp(
                            int(due_ms) / 1000, tz=timezone.utc
                        ).astimezone(tz_obj).isoformat()
                elif action == "attach_phone_escalation":
                    cur_esc = list(target.get("escalation_policy") or [])
                    if not cur_esc:
                        cur_esc = [{"delay_min": 0, "channel": "telegram", "require_ack": True}]
                    next_delay = max((int(s.get("delay_min") or 0) for s in cur_esc), default=0) + 5
                    cur_esc.append({"delay_min": next_delay, "channel": "phone_call", "require_ack": True})
                    plan["allow_phone_call"] = True
                    plan["ack_required"] = True
                    plan["escalation_policy"] = cur_esc
                    if not phone_enabled:
                        phone_call_warning = (
                            "Phone wake-up calling is currently OFF or unverified in Reminder Settings. "
                            "Phone escalation will be saved on this reminder and will fall back to Telegram until you verify your number and opt in."
                        )
                plans.append(plan)

            return {
                "ok": True,
                "intents": intents,
                "plans": plans,
                "needs_clarification": bool(clarifications),
                "clarification_requests": clarifications,
                "confidence": float(ext.get("overall_confidence") or 0.85),
                "extraction": ext,
                "phone_call_warning": phone_call_warning,
                "conversational_preview": (
                    clarifications[0]["question"]
                    if clarifications
                    else f"Ready to {action} reminder '{plans[0]['title']}'."
                ),
            }

        # Conditional reminders ("Kalau gw belum pulang jam 9, remind gw buat kabarin Ataa" / "Kalau hujan, ingetin gw bawa payung.")
        if primary_intent == "CREATE_CONDITION" and ext.get("conditions"):
            cond = ext["conditions"][0]
            eval_ms = cond.get("evaluate_at_ms")
            trig_type = str(cond.get("trigger_type") or "deadline_incomplete")
            title = _clean_conditional_title(cond.get("then_text", ""), cond.get("when_text", ""))
            if not eval_ms and self.context_resolver is not None and trig_type == "weather_rain":
                ctx_w = self.context_resolver.resolve_context(
                    raw_text,
                    now=ref_now,
                    timezone_name=tz_name,
                )
                if ctx_w.get("matched") and not ctx_w.get("needs_clarification"):
                    prop = ctx_w.get("proposal") or {}
                    if prop.get("scheduled_at_ms"):
                        eval_ms = int(prop["scheduled_at_ms"])
                        cond = {
                            **cond,
                            "trigger_type": prop.get("condition_trigger_type") or "weather_rain_before_departure",
                            "condition_config": prop.get("condition_config") or {},
                            "context_note": prop.get("context_note"),
                        }
            if not eval_ms:
                clarifications.append(
                    {
                        "field": "time",
                        "question": (
                            "Jam berapa berangkat atau jam berapa gw harus cek prakiraan hujan?"
                            if trig_type == "weather_rain"
                            else "Jam berapa kondisi reminder ini harus dicek?"
                        ),
                    }
                )
            else:
                local_iso = datetime.fromtimestamp(int(eval_ms) / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
                cat = "travel_commute" if trig_type == "weather_rain" else "conditional"
                plans.append(
                    {
                        "action": "create",
                        "title": title,
                        "description": f"Condition: {cond.get('when_text', '')} -> {cond.get('then_text', '')}",
                        "scheduled_at_ms": int(eval_ms),
                        "scheduled_local_iso": local_iso,
                        "timezone": tz_name,
                        "category": cat,
                        "priority": _infer_reminder_priority(raw_text, category=cat),
                        "reminder_type": "conditional",
                        "rrule": None,
                        "offset_minutes": int(cond.get("followup_delay_min") or 0),
                        "channels": list(settings.get("default_channels") or ["telegram", "desktop", "web"]),
                        "escalation_policy": [],
                        "allow_phone_call": False,
                        "ack_required": False,
                        "confidence": float(cond.get("confidence") or 0.88),
                        "idempotency_key": f"nl:{ext.get('idempotency_key')}:cond0",
                        "metadata": {
                            "condition": cond,
                            "condition_trigger_type": cond.get("trigger_type"),
                            "condition_config": cond.get("condition_config") or {},
                            "nl_raw": raw_text,
                        },
                    }
                )
            return {
                "ok": True,
                "intents": intents,
                "plans": plans,
                "needs_clarification": bool(clarifications),
                "clarification_requests": clarifications,
                "confidence": float(ext.get("overall_confidence") or 0.88),
                "extraction": ext,
                "phone_call_warning": None,
                "conversational_preview": (
                    clarifications[0]["question"]
                    if clarifications
                    else f"Conditional reminder '{title}' scheduled for {plans[0]['scheduled_local_iso']}."
                ),
            }

        # Phase N1: Context-aware commute departure, weather-early departure & implicit schedule anchor resolution
        temp_full = resolve_temporal_expression(ext.get("normalized_text") or raw_text, now=ref_now, tz=tz_obj)
        if self.context_resolver is not None and primary_intent in (
            "CREATE_REMINDER",
            "CREATE_EVENT",
            "CREATE_TASK",
            "CREATE_CONDITION",
            "CONVERSATION",
        ):
            explicit_arrival_ms: int | None = None
            if temp_full.has_time and temp_full.due_at_ms:
                explicit_arrival_ms = int(temp_full.due_at_ms)
            elif ext.get("events") and ext["events"][0].get("start_at_ms"):
                explicit_arrival_ms = int(ext["events"][0]["start_at_ms"])
            elif ext.get("reminders") and ext["reminders"][0].get("scheduled_at_ms") and temp_full.has_time:
                explicit_arrival_ms = int(ext["reminders"][0]["scheduled_at_ms"])

            ctx_res = self.context_resolver.resolve_context(
                raw_text,
                now=ref_now,
                timezone_name=tz_name,
                explicit_arrival_ms=explicit_arrival_ms,
            )
            if ctx_res.get("matched"):
                kind = ctx_res.get("resolution_kind")
                if ctx_res.get("needs_clarification"):
                    q_ctx = str(ctx_res.get("question") or "Kapan jadwalnya supaya gw bisa atur pengingatnya?")
                    clarifications = [{"field": "context_time", "question": q_ctx}]
                    return {
                        "ok": True,
                        "intents": ["CREATE_REMINDER"],
                        "plans": [],
                        "needs_clarification": True,
                        "clarification_requests": clarifications,
                        "confidence": 0.55,
                        "extraction": ext,
                        "context_resolution": ctx_res,
                        "phone_call_warning": None,
                        "conversational_preview": q_ctx,
                    }
                prop = ctx_res.get("proposal") or {}
                if prop.get("scheduled_at_ms"):
                    # Keep user's actual item title for implicit prep reminders ("bawa laptop")
                    prop_title = prop.get("title")
                    if kind == "implicit_schedule_anchor" or not prop_title:
                        extracted_title = ""
                        if ext.get("reminders"):
                            extracted_title = str(ext["reminders"][0].get("target_title") or "").strip()
                        elif ext.get("tasks"):
                            extracted_title = str(ext["tasks"][0].get("title") or "").strip()
                        if not extracted_title:
                            cleaned_item = re.sub(
                                r"^(?:besok|tomorrow|lusa|hari\s+ini|tolong|please)?\s*"
                                r"(?:ingetin|ingatkan|remind(?:\s+me)?)\s*(?:gw|gua|aku|saya|me)?\s*(?:buat|untuk|to)?\s*",
                                "",
                                raw_text,
                                flags=re.I,
                            ).strip(" .!?")
                            extracted_title = (cleaned_item[0].upper() + cleaned_item[1:]) if cleaned_item else "Reminder"
                        prop_title = extracted_title
                    plans.append(
                        {
                            "action": "create",
                            "title": prop_title,
                            "description": prop.get("context_note") or raw_text,
                            "scheduled_at_ms": int(prop["scheduled_at_ms"]),
                            "scheduled_local_iso": prop.get("scheduled_local_iso"),
                            "timezone": tz_name,
                            "event_id": prop.get("event_id"),
                            "category": prop.get("category") or "travel_commute",
                            "priority": prop.get("priority") or "high",
                            "reminder_type": prop.get("reminder_type") or "one_time",
                            "rrule": None,
                            "offset_minutes": 0,
                            "channels": list(settings.get("default_channels") or ["telegram", "desktop", "web"]),
                            "escalation_policy": [],
                            "allow_phone_call": False,
                            "ack_required": False,
                            "confidence": 0.92,
                            "idempotency_key": f"nl:{ext.get('idempotency_key')}:ctx0",
                            "metadata": {
                                "nl_raw": raw_text,
                                "source_interface": source_interface,
                                "context_resolution": prop.get("context_meta") or {"resolution_kind": kind},
                                "condition_trigger_type": prop.get("condition_trigger_type"),
                                "condition_config": prop.get("condition_config"),
                            },
                        }
                    )
                    return {
                        "ok": True,
                        "intents": ["CREATE_CONDITION" if kind == "weather_departure_condition" else "CREATE_REMINDER"],
                        "plans": plans,
                        "needs_clarification": False,
                        "clarification_requests": [],
                        "confidence": 0.92,
                        "extraction": ext,
                        "context_resolution": ctx_res,
                        "phone_call_warning": None,
                        "conversational_preview": f"{prop_title} — {prop.get('context_note') or prop.get('scheduled_local_iso', '')[:16]}",
                    }

        # Standalone pre-event offset without an explicit clock time ("Ingetin gw 30 menit sebelum kelas.")
        if temp_full.reminder_offset_min and not temp_full.has_time and not ext.get("events") and not ext.get("reminders"):
            matched_evs = self._find_matching_upcoming_events(raw_text, now_ms=now_ms)
            if len(matched_evs) > 1:
                ev_names = ", ".join(f"'{e['title']}'" for e in matched_evs[:4])
                q_amb = f"Ada beberapa jadwal yang cocok ({ev_names}). Yang mana yang mau diingetin {temp_full.reminder_offset_min} menit sebelumnya?"
                clarifications.append(
                    {
                        "field": "target",
                        "question": q_amb,
                        "candidates": matched_evs[:5],
                    }
                )
                return {
                    "ok": True,
                    "intents": ["CREATE_REMINDER"],
                    "plans": [],
                    "needs_clarification": True,
                    "clarification_requests": clarifications,
                    "confidence": 0.5,
                    "extraction": ext,
                    "phone_call_warning": None,
                    "conversational_preview": q_amb,
                }
            if len(matched_evs) == 1:
                matched_ev = matched_evs[0]
                offsets = temp_full.reminder_offsets_min or [temp_full.reminder_offset_min]
                for o_idx, off_min in enumerate(offsets):
                    sched_ms = int(matched_ev["start_ms"]) - int(off_min) * 60_000
                    local_iso = datetime.fromtimestamp(sched_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
                    cat = _infer_reminder_category(matched_ev["title"])
                    plans.append(
                        {
                            "action": "create",
                            "title": f"{matched_ev['title']} ({off_min}m before)",
                            "description": raw_text,
                            "scheduled_at_ms": sched_ms,
                            "scheduled_local_iso": local_iso,
                            "timezone": tz_name,
                            "event_id": matched_ev.get("event_id"),
                            "category": cat,
                            "priority": _infer_reminder_priority(raw_text, category=cat),
                            "reminder_type": "offset",
                            "rrule": None,
                            "offset_minutes": int(off_min),
                            "channels": list(settings.get("default_channels") or ["telegram", "desktop", "web"]),
                            "escalation_policy": [],
                            "allow_phone_call": False,
                            "ack_required": False,
                            "confidence": 0.9,
                            "idempotency_key": f"nl:{ext.get('idempotency_key')}:off{o_idx}",
                            "metadata": {"nl_raw": raw_text, "linked_event_title": matched_ev["title"]},
                        }
                    )
                return {
                    "ok": True,
                    "intents": ["CREATE_REMINDER"],
                    "plans": plans,
                    "needs_clarification": False,
                    "clarification_requests": [],
                    "confidence": 0.9,
                    "extraction": ext,
                    "phone_call_warning": None,
                    "conversational_preview": f"Scheduled {len(plans)} pre-event reminder(s) for '{matched_ev['title']}'.",
                }
            else:
                q_off = f"Acaranya mulai jam berapa supaya gw bisa ingetin {temp_full.reminder_offset_min} menit sebelumnya?"
                clarifications.append({"field": "time", "question": q_off})
                return {
                    "ok": True,
                    "intents": ["CREATE_REMINDER"],
                    "plans": [],
                    "needs_clarification": True,
                    "clarification_requests": clarifications,
                    "confidence": 0.45,
                    "extraction": ext,
                    "phone_call_warning": None,
                    "conversational_preview": q_off,
                }

        # Standard single or multi-reminder creation from extracted reminders + recurring/scheduled tasks
        used_titles_ms: set[tuple[str, int]] = set()
        plan_idx = 0

        for rem in ext.get("reminders") or []:
            sched_ms = rem.get("scheduled_at_ms")
            title = str(rem.get("target_title") or "").strip() or "Reminder"
            if not sched_ms:
                continue
            key = (title.lower(), int(sched_ms))
            if key in used_titles_ms:
                continue
            used_titles_ms.add(key)

            cat = str(rem.get("category") or _infer_reminder_category(f"{title} {raw_text}"))
            allow_call = bool(rem.get("allow_phone_call", False))
            prio = str(rem.get("priority") or _infer_reminder_priority(raw_text, category=cat, allow_phone_call=allow_call))
            off_min = int(rem.get("offset_minutes") or 0)
            rrule_raw = rem.get("rrule")
            rrule_norm = normalize_rrule_string(rrule_raw) if rrule_raw else None
            rem_type = str(rem.get("reminder_type") or ("recurring" if rrule_norm else ("offset" if off_min > 0 else "one_time")))
            esc = list(rem.get("escalation_policy") or [])
            channels = list(settings.get("default_channels") or ["telegram", "desktop", "web"])
            if allow_call and "phone_call" not in channels:
                channels.append("phone_call")
            if allow_call and not phone_enabled:
                phone_call_warning = (
                    "Phone wake-up calling is currently OFF or unverified in Reminder Settings. "
                    "Your reminder will be saved with phone escalation enabled, and will fall back to Telegram/Desktop until you verify your number and opt in."
                )

            local_iso = datetime.fromtimestamp(int(sched_ms) / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
            plans.append(
                {
                    "action": "create",
                    "title": f"{title} ({off_min}m before)" if (off_min > 0 and "before" not in title.lower()) else title,
                    "description": raw_text if len(ext.get("reminders") or []) == 1 else "",
                    "scheduled_at_ms": int(sched_ms),
                    "scheduled_local_iso": local_iso,
                    "timezone": tz_name,
                    "category": cat,
                    "priority": prio,
                    "reminder_type": rem_type,
                    "rrule": rrule_norm,
                    "offset_minutes": off_min,
                    "channels": channels,
                    "escalation_policy": esc,
                    "allow_phone_call": allow_call,
                    "ack_required": bool(rem.get("ack_required", allow_call or bool(esc))),
                    "confidence": float(ext.get("overall_confidence") or 0.9),
                    "idempotency_key": f"nl:{ext.get('idempotency_key')}:r{plan_idx}",
                    "metadata": {"nl_raw": raw_text, "source_interface": source_interface},
                }
            )
            plan_idx += 1

        # Include scheduled or recurring tasks that didn't already produce an entry in `reminders[]`
        for task_item in ext.get("tasks") or []:
            sched_ms = task_item.get("reminder_at_ms") or task_item.get("due_at_ms")
            title = str(task_item.get("title") or "").strip()
            if not title or not sched_ms:
                continue
            key = (title.lower(), int(sched_ms))
            if key in used_titles_ms:
                continue
            used_titles_ms.add(key)

            rrule_raw = task_item.get("recurrence")
            rrule_norm = normalize_rrule_string(rrule_raw) if rrule_raw else None
            cat = str(task_item.get("category") or _infer_reminder_category(f"{title} {raw_text}"))
            prio = str(task_item.get("priority") or _infer_reminder_priority(raw_text, category=cat))
            local_iso = datetime.fromtimestamp(int(sched_ms) / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
            plans.append(
                {
                    "action": "create",
                    "title": title,
                    "description": "",
                    "scheduled_at_ms": int(sched_ms),
                    "scheduled_local_iso": local_iso,
                    "timezone": tz_name,
                    "category": cat,
                    "priority": prio,
                    "reminder_type": "recurring" if rrule_norm else "one_time",
                    "rrule": rrule_norm,
                    "offset_minutes": 0,
                    "channels": list(settings.get("default_channels") or ["telegram", "desktop", "web"]),
                    "escalation_policy": [],
                    "allow_phone_call": False,
                    "ack_required": False,
                    "confidence": float(task_item.get("confidence") or ext.get("overall_confidence") or 0.88),
                    "idempotency_key": f"nl:{ext.get('idempotency_key')}:t{plan_idx}",
                    "metadata": {"nl_raw": raw_text, "source_interface": source_interface},
                }
            )
            plan_idx += 1

        if not plans and not clarifications:
            clarifications.append(
                {
                    "field": "time",
                    "question": "Kapan reminder ini mau dijadwalkan? Sebutkan tanggal dan jamnya ya.",
                }
            )

        preview = (
            clarifications[0]["question"]
            if clarifications
            else (
                f"Prepared {len(plans)} reminder(s): "
                + "; ".join(f"{p['title']} @ {p.get('scheduled_local_iso', '')[:16]}" for p in plans[:3])
            )
        )
        return {
            "ok": True,
            "intents": intents,
            "plans": plans,
            "needs_clarification": bool(clarifications),
            "clarification_requests": clarifications,
            "confidence": float(ext.get("overall_confidence") or 0.85),
            "extraction": ext,
            "phone_call_warning": phone_call_warning,
            "conversational_preview": preview,
        }

    def parse_and_execute(
        self,
        text: str,
        *,
        thread_id: str | None = None,
        timezone_name: str | None = None,
        source_interface: str = "web",
        execute: bool = False,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Parse natural language reminder input and optionally apply canonical mutations."""
        settings = self.reminder_service.get_settings()
        tz_name, tz_obj = _resolve_tz_obj(timezone_name or settings.get("timezone"))
        ref_now = (now or datetime.now(tz_obj)).astimezone(tz_obj)
        scope = self._scope_thread(thread_id)

        # 1. Check multi-turn pending clarification follow-up first
        followup = self._clarifications.apply_followup(scope, text, now=ref_now, tz=tz_obj)
        if followup is not None:
            if followup.get("status") == "cancelled":
                return {
                    "ok": True,
                    "intents": ["NO_OP_NEGATED"],
                    "plans": [],
                    "executed": [],
                    "reminders": [],
                    "needs_clarification": False,
                    "clarification_requests": [],
                    "confidence": 0.99,
                    "phone_call_warning": None,
                    "conversational_preview": "Oke, draft reminder dibatalkan.",
                }
            ext = followup["extraction"]
            planned = self._build_plans_from_extraction(
                ext,
                raw_text=str(ext.get("normalized_text") or text),
                thread_id=thread_id,
                tz_name=tz_name,
                tz_obj=tz_obj,
                ref_now=ref_now,
                source_interface=source_interface,
            )
            planned["clarification_resolved"] = True
        else:
            ext = extract_structured_intent(text, now=ref_now, tz=tz_obj)
            planned = self._build_plans_from_extraction(
                ext,
                raw_text=normalize_conversational_text(text) or text,
                thread_id=thread_id,
                tz_name=tz_name,
                tz_obj=tz_obj,
                ref_now=ref_now,
                source_interface=source_interface,
            )

        if planned["needs_clarification"]:
            if execute and thread_id:
                self._clarifications.set_pending(scope, ext)
            planned["executed"] = []
            planned["reminders"] = []
            return planned

        if not execute:
            planned["executed"] = []
            planned["reminders"] = []
            return planned

        # 2. Execute each canonical plan against ReminderService
        executed: list[dict[str, Any]] = []
        touched_reminders: list[dict[str, Any]] = []

        for plan in planned["plans"]:
            act = plan.get("action")
            if act == "create":
                res = self.reminder_service.create_reminder(
                    title=plan["title"],
                    description=plan.get("description") or "",
                    scheduled_at_ms=plan["scheduled_at_ms"],
                    timezone_name=plan.get("timezone") or tz_name,
                    offset_minutes=int(plan.get("offset_minutes") or 0),
                    event_id=plan.get("event_id"),
                    reminder_type=plan.get("reminder_type") or "one_time",
                    category=plan.get("category") or "personal",
                    priority=plan.get("priority") or "normal",
                    rrule=plan.get("rrule"),
                    channels=plan.get("channels"),
                    escalation_policy=plan.get("escalation_policy"),
                    allow_phone_call=bool(plan.get("allow_phone_call", False)),
                    ack_required=bool(plan.get("ack_required", False)),
                    thread_id=thread_id,
                    source_interface=source_interface,
                    idempotency_key=plan.get("idempotency_key"),
                    metadata=plan.get("metadata"),
                )
                rem = res["reminder"]
                if thread_id:
                    self._last_thread_reminder[thread_id] = rem["id"]
                executed.append({"action": "create", "deduplicated": bool(res.get("deduplicated")), "reminder_id": rem["id"]})
                touched_reminders.append(rem)
            elif act == "snooze":
                res = self.reminder_service.snooze_reminder(
                    plan["reminder_id"],
                    minutes=plan.get("minutes"),
                    until_ms=plan.get("until_ms"),
                    source_interface=source_interface,
                )
                executed.append({"action": "snooze", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "ack":
                res = self.reminder_service.acknowledge_reminder(plan["reminder_id"], via=source_interface)
                executed.append({"action": "ack", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "complete":
                res = self.reminder_service.complete_reminder(plan["reminder_id"], source_interface=source_interface)
                executed.append({"action": "complete", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "cancel":
                res = self.reminder_service.cancel_reminder(plan["reminder_id"], source_interface=source_interface)
                executed.append({"action": "cancel", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "mute":
                res = self.reminder_service.update_reminder(
                    plan["reminder_id"],
                    {"muted": True},
                    source_interface=source_interface,
                )
                executed.append({"action": "mute", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "reschedule" and plan.get("scheduled_at_ms"):
                res = self.reminder_service.update_reminder(
                    plan["reminder_id"],
                    {"scheduled_at_ms": plan["scheduled_at_ms"]},
                    expected_revision=plan.get("expected_revision"),
                    source_interface=source_interface,
                )
                executed.append({"action": "reschedule", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])
            elif act == "attach_phone_escalation":
                res = self.reminder_service.update_reminder(
                    plan["reminder_id"],
                    {
                        "allow_phone_call": True,
                        "ack_required": True,
                        "escalation_policy": plan.get("escalation_policy") or [],
                    },
                    expected_revision=plan.get("expected_revision"),
                    source_interface=source_interface,
                )
                executed.append({"action": "attach_phone_escalation", "reminder_id": plan["reminder_id"]})
                touched_reminders.append(res["reminder"])

        planned["executed"] = executed
        planned["reminders"] = touched_reminders
        if touched_reminders:
            planned["conversational_preview"] = (
                f"Done ({len(touched_reminders)} reminder): "
                + ", ".join(f"{r['title']} [{r['lifecycle_state']}]" for r in touched_reminders[:3])
            )
        return planned
