"""
Phase N1 — Context-Aware Reminder Resolver (`reminder_context.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Consults authorized AOI context sources without duplicating any data stores:
- KULON campus schedule (`campus_engine.build_campus_briefing` via `SnapshotStore`)
- Custom / Google Calendar events (`ProactiveEngine.list_calendar_events`)
- Personal OS projects & world state (`PersonalOSEngine`)
- Active canonical reminders (`ReminderService`)
- Opt-in Commute Profiles & cached weather (`CommutePlanner`, `OpsEngine`)

Safety invariant: NEVER invents schedule times, locations, or weather forecasts.
If context is absent or ambiguous, returns structured clarification options.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from campus_engine import build_campus_briefing
from commute_planner import CommutePlanner

_BRING_OR_PREP_RE = re.compile(
    r"\b(bawa|bring|siapin|siapkan|pack|charge|cas|cek\s+cuaca|check\s+weather|jangan\s+lupa\s+bawa)\b",
    re.I,
)
_DEPARTURE_RE = re.compile(
    r"\b(berangkat|jalan\s+ke|leave\s+for|depart|otw|supaya\s+(?:nggak|gak|tidak|ga)\s+telat|"
    r"biar\s+(?:nggak|gak|tidak|ga)\s+telat|so\s+i(?:'m|\s+am)?\s+not\s+late|on\s+time\s+for)\b",
    re.I,
)
_WEATHER_EARLY_RE = re.compile(
    r"\b(hujan|rain|gerimis|badai|storm|cuaca\s+buruk)\b.*\b(lebih\s+awal|earlier|berangkat|depart|payung|umbrella|jas\s+hujan)\b|"
    r"\b(lebih\s+awal|earlier|berangkat|depart|payung|umbrella|jas\s+hujan)\b.*\b(hujan|rain|gerimis|badai|storm|cuaca\s+buruk)\b",
    re.I,
)
_TIME_RANGE_START_RE = re.compile(r"\b(\d{1,2})[:.](\d{2})\b")


def _safe_tz(tz_name: str | None) -> tuple[str, ZoneInfo]:
    candidate = (tz_name or "").strip() or "Asia/Jakarta"
    try:
        return candidate, ZoneInfo(candidate)
    except ZoneInfoNotFoundError:
        return "Asia/Jakarta", ZoneInfo("Asia/Jakarta")


def _parse_hhmm_on_date(time_str: str, target_day: date, tz_obj: ZoneInfo) -> int | None:
    m = _TIME_RANGE_START_RE.search(time_str or "")
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None
    dt = datetime(target_day.year, target_day.month, target_day.day, hh, mm, tzinfo=tz_obj)
    return int(dt.astimezone(timezone.utc).timestamp() * 1000)


class ReminderContextResolver:
    """Resolves surrounding personal context for implicit, commute, and weather-aware reminders."""

    def __init__(
        self,
        *,
        reminder_service: Any,
        commute_planner: CommutePlanner | None = None,
        proactive_engine: Any | None = None,
        personal_os: Any | None = None,
        ops_engine: Any | None = None,
        store: Any | None = None,
    ) -> None:
        self.reminder_service = reminder_service
        self.commute_planner = commute_planner or CommutePlanner(
            connect_fn=reminder_service._connect,
            lock=reminder_service._lock,
        )
        self.proactive_engine = proactive_engine
        self.personal_os = personal_os
        self.ops_engine = ops_engine
        self.store = store

    def _get_cached_weather(self) -> dict[str, Any] | None:
        if self.ops_engine is None:
            return None
        cached = getattr(self.ops_engine, "_commute_mem_cache", None)
        if isinstance(cached, dict) and cached.get("ok"):
            return cached
        return None

    def collect_day_anchors(
        self,
        *,
        target_date: date,
        tz_obj: ZoneInfo,
        campus_data: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Gather chronological schedule anchors (campus classes + calendar events) for `target_date`."""
        anchors: list[dict[str, Any]] = []
        seen: set[tuple[str, int]] = set()

        # 1. KULON campus classes for target_date
        raw_campus = campus_data
        if raw_campus is None and self.store is not None and hasattr(self.store, "read_campus_cache"):
            try:
                raw_campus = self.store.read_campus_cache()
            except Exception:
                raw_campus = None
        if isinstance(raw_campus, dict) and raw_campus.get("courses"):
            try:
                ref_dt = datetime(target_date.year, target_date.month, target_date.day, 7, 0, tzinfo=tz_obj)
                briefing = build_campus_briefing(raw_campus, query=target_date.isoformat(), now=ref_dt)
                for cls in briefing.get("classes") or []:
                    start_ms = _parse_hhmm_on_date(str(cls.get("time") or ""), target_date, tz_obj)
                    if start_ms is None:
                        continue
                    title = str(cls.get("subject") or "Kelas KULON").strip()
                    key = (title.lower(), start_ms)
                    if key not in seen:
                        seen.add(key)
                        anchors.append(
                            {
                                "source": "campus_kulon",
                                "entity_type": "campus_class",
                                "entity_id": str(cls.get("code") or title.lower().replace(" ", "_")[:32]),
                                "title": title,
                                "location_hint": "kampus undira",
                                "start_ms": start_ms,
                                "start_local_iso": datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat(),
                                "category": "academic",
                            }
                        )
            except Exception:
                pass

        # 2. Calendar events from ProactiveEngine
        if self.proactive_engine is not None and hasattr(self.proactive_engine, "list_calendar_events"):
            try:
                events = self.proactive_engine.list_calendar_events() or []
                for ev in events:
                    start_iso = ev.get("start_iso") or ev.get("start_time")
                    if not start_iso:
                        continue
                    try:
                        dt = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=tz_obj)
                        local_dt = dt.astimezone(tz_obj)
                    except ValueError:
                        continue
                    if local_dt.date() != target_date:
                        continue
                    start_ms = int(local_dt.astimezone(timezone.utc).timestamp() * 1000)
                    title = str(ev.get("title") or "Event").strip()
                    key = (title.lower(), start_ms)
                    if key not in seen:
                        seen.add(key)
                        loc = str(ev.get("location") or ev.get("notes") or title).strip()
                        anchors.append(
                            {
                                "source": "calendar",
                                "entity_type": "event",
                                "entity_id": str(ev.get("id") or ""),
                                "title": title,
                                "location_hint": loc,
                                "start_ms": start_ms,
                                "start_local_iso": local_dt.isoformat(),
                                "category": "academic" if any(k in title.lower() for k in ("kelas", "kuliah", "campus", "undira")) else "appointments",
                            }
                        )
            except Exception:
                pass

        anchors.sort(key=lambda a: int(a["start_ms"]))
        return anchors

    def resolve_context(
        self,
        text: str,
        *,
        now: datetime | None = None,
        timezone_name: str = "Asia/Jakarta",
        explicit_arrival_ms: int | None = None,
        target_date_override: date | None = None,
        weather_snapshot: dict[str, Any] | None = None,
        campus_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Inspect surrounding AOI context for a natural-language reminder request.
        Returns:
          - `matched`: True if context produced a concrete schedule/departure/condition proposal
          - `resolution_kind`: 'commute_departure' | 'weather_departure_condition' | 'implicit_schedule_anchor' | 'none'
          - `needs_clarification`: True if ambiguous or missing required schedule/route context
          - `proposal`: concrete schedule + breakdown + provenance (when `matched` and not `needs_clarification`)
        """
        tz_str, tz_obj = _safe_tz(timezone_name)
        ref_now = (now or datetime.now(tz_obj)).astimezone(tz_obj)
        raw = (text or "").strip()
        low = raw.lower()

        explicit_date_word = False
        if target_date_override is not None:
            t_date = target_date_override
            explicit_date_word = True
        elif re.search(r"\b(lusa|day\s+after\s+tomorrow)\b", low):
            t_date = ref_now.date() + timedelta(days=2)
            explicit_date_word = True
        elif re.search(r"\b(besok|tomorrow|bsk)\b", low):
            t_date = ref_now.date() + timedelta(days=1)
            explicit_date_word = True
        elif re.search(r"\b(hari\s+ini|today|nanti)\b", low):
            t_date = ref_now.date()
            explicit_date_word = True
        else:
            t_date = ref_now.date()

        anchors = self.collect_day_anchors(target_date=t_date, tz_obj=tz_obj, campus_data=campus_data)
        now_ms = int(ref_now.astimezone(timezone.utc).timestamp() * 1000)
        if not explicit_date_word:
            # Filter to upcoming anchors today; if none remain today, check tomorrow
            upcoming_today = [a for a in anchors if int(a["start_ms"]) > now_ms]
            if upcoming_today:
                anchors = upcoming_today
            else:
                anchors = self.collect_day_anchors(
                    target_date=ref_now.date() + timedelta(days=1),
                    tz_obj=tz_obj,
                    campus_data=campus_data,
                )
        weather = weather_snapshot if weather_snapshot is not None else self._get_cached_weather()

        is_weather_early = bool(_WEATHER_EARLY_RE.search(raw))
        is_departure = bool(_DEPARTURE_RE.search(raw))
        is_bring_prep = bool(_BRING_OR_PREP_RE.search(raw))

        # 1. Weather-conditional early departure ("Ingetin gw berangkat lebih awal kalau hujan")
        if is_weather_early and is_departure:
            anchor = anchors[0] if anchors else None
            arrival_ms = explicit_arrival_ms or (anchor["start_ms"] if anchor else None)
            dest_hint = raw + (f" {anchor['location_hint']} {anchor['title']}" if anchor else "")
            if arrival_ms is None:
                return {
                    "ok": True,
                    "matched": True,
                    "resolution_kind": "weather_departure_condition",
                    "needs_clarification": True,
                    "question": "Jam berapa target tiba atau jadwal berangkatnya supaya gw bisa cek hujan sebelum berangkat?",
                    "anchors_checked": anchors,
                }
            plan = self.commute_planner.calculate_departure_plan(
                arrival_at_ms=int(arrival_ms),
                destination_hint=dest_hint,
                weather_snapshot=weather,
                timezone_name=tz_str,
            )
            if not plan.get("ok"):
                return {
                    "ok": True,
                    "matched": True,
                    "resolution_kind": "weather_departure_condition",
                    "needs_clarification": True,
                    "question": plan.get("question"),
                    "available_profiles": plan.get("available_profiles", []),
                }
            # Evaluate condition 60 min before normal departure
            eval_ms = int(plan["departure_at_ms"]) - 60 * 60_000
            return {
                "ok": True,
                "matched": True,
                "resolution_kind": "weather_departure_condition",
                "needs_clarification": False,
                "anchor": anchor,
                "commute_plan": plan,
                "proposal": {
                    "title": f"Berangkat lebih awal kalau hujan ({plan['profile']['destination_label']})",
                    "scheduled_at_ms": eval_ms,
                    "scheduled_local_iso": datetime.fromtimestamp(eval_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat(),
                    "category": "travel_commute",
                    "priority": "high",
                    "reminder_type": "conditional",
                    "condition_trigger_type": "weather_rain_before_departure",
                    "condition_config": {
                        "location_key": plan["profile"]["origin_key"],
                        "destination_key": plan["profile"]["destination_key"],
                        "arrival_at_ms": int(arrival_ms),
                        "baseline_departure_at_ms": int(plan["departure_at_ms"]),
                        "rain_buffer_minutes": int(plan["profile"]["rain_buffer_minutes"]),
                        "threshold_prob_pct": 50,
                        "threshold_rain_mm": 0.5,
                    },
                    "context_note": plan["explanation"],
                },
            }

        # 2. Commute departure planning ("Besok kelas jam 9. Ingetin gw berangkat supaya nggak telat.")
        if is_departure:
            anchor = self._select_best_anchor(raw, anchors)
            arrival_ms = explicit_arrival_ms or (anchor["start_ms"] if anchor else None)
            if arrival_ms is None:
                return {
                    "ok": True,
                    "matched": True,
                    "resolution_kind": "commute_departure",
                    "needs_clarification": True,
                    "question": "Acaranya mulai jam berapa dan tujuannya ke mana supaya gw bisa hitung waktu berangkat?",
                    "anchors_checked": anchors,
                }
            dest_hint = raw + (f" {anchor['location_hint']} {anchor['title']}" if anchor else "")
            plan = self.commute_planner.calculate_departure_plan(
                arrival_at_ms=int(arrival_ms),
                destination_hint=dest_hint,
                weather_snapshot=weather,
                timezone_name=tz_str,
            )
            if not plan.get("ok"):
                return {
                    "ok": True,
                    "matched": True,
                    "resolution_kind": "commute_departure",
                    "needs_clarification": True,
                    "question": plan.get("question"),
                    "available_profiles": plan.get("available_profiles", []),
                }
            return {
                "ok": True,
                "matched": True,
                "resolution_kind": "commute_departure",
                "needs_clarification": False,
                "anchor": anchor,
                "commute_plan": plan,
                "proposal": {
                    "title": f"Berangkat ke {plan['profile']['destination_label']}",
                    "scheduled_at_ms": int(plan["prep_start_at_ms"]),
                    "scheduled_local_iso": plan["prep_start_local_iso"],
                    "departure_at_ms": int(plan["departure_at_ms"]),
                    "category": "travel_commute",
                    "priority": "high",
                    "reminder_type": "one_time",
                    "location_key": plan["profile"]["destination_key"],
                    "event_id": anchor.get("entity_id") if anchor and anchor.get("entity_type") == "event" else None,
                    "context_note": plan["explanation"],
                    "context_meta": {
                        "resolution_kind": "commute_departure",
                        "commute_profile_id": plan["profile"]["id"],
                        "breakdown": plan["breakdown"],
                        "provenance": plan["provenance"],
                        "anchor": anchor,
                    },
                },
            }

        # 3. Implicit schedule anchor ("Besok ingetin gw bawa laptop")
        if is_bring_prep and explicit_arrival_ms is None:
            if not anchors:
                return {
                    "ok": True,
                    "matched": False,
                    "resolution_kind": "implicit_schedule_anchor",
                    "needs_clarification": True,
                    "question": (
                        f"Belum ada jadwal kuliah/kalender tercatat untuk {t_date.isoformat()}. "
                        "Jam berapa kamu mau diingetin?"
                    ),
                    "anchors_checked": [],
                }
            # Anchor to first morning/day activity of target_date
            anchor = self._select_best_anchor(raw, anchors) or anchors[0]
            plan = self.commute_planner.calculate_departure_plan(
                arrival_at_ms=int(anchor["start_ms"]),
                destination_hint=f"{anchor['location_hint']} {anchor['title']}",
                weather_snapshot=weather,
                timezone_name=tz_str,
            )
            if plan.get("ok"):
                lead_ms = int(plan["prep_start_at_ms"])
                lead_desc = plan["explanation"]
                loc_key = plan["profile"]["destination_key"]
            else:
                lead_ms = int(anchor["start_ms"]) - 60 * 60_000
                lead_desc = f"Anchored 60 min before '{anchor['title']}' ({anchor['start_local_iso'][11:16]})."
                loc_key = None
            local_iso = datetime.fromtimestamp(lead_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat()
            return {
                "ok": True,
                "matched": True,
                "resolution_kind": "implicit_schedule_anchor",
                "needs_clarification": False,
                "anchor": anchor,
                "commute_plan": plan if plan.get("ok") else None,
                "proposal": {
                    "scheduled_at_ms": lead_ms,
                    "scheduled_local_iso": local_iso,
                    "category": anchor.get("category") or "personal",
                    "location_key": loc_key,
                    "event_id": anchor.get("entity_id") if anchor.get("entity_type") == "event" else None,
                    "context_note": f"Linked to {anchor['title']} ({anchor['start_local_iso'][11:16]}). {lead_desc}",
                    "context_meta": {
                        "resolution_kind": "implicit_schedule_anchor",
                        "anchor": anchor,
                        "commute_used": bool(plan.get("ok")),
                    },
                },
            }

        return {
            "ok": True,
            "matched": False,
            "resolution_kind": "none",
            "needs_clarification": False,
            "anchors_checked": anchors,
        }

    def _select_best_anchor(self, raw: str, anchors: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not anchors:
            return None
        low = (raw or "").lower()
        for a in anchors:
            hay = f"{a.get('title', '')} {a.get('location_hint', '')}".lower()
            if any(w in low and w in hay for w in ("kelas", "kuliah", "campus", "kampus", "undira", "kantor", "office", "meeting", "rapat")):
                return a
        return anchors[0]
