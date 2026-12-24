"""Deterministic temporal helpers shared by chat and cognitive memory.

Timestamps in memory are evidence timestamps. Recording, retrieving, or
consolidating a memory must never silently replace its original time anchor.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Jakarta"
_ID_DAYS = ("Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu")
_ID_MONTHS = (
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember",
)
_EN_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_EN_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_NUMBER_WORDS = {
    "satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5,
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
}


def configured_timezone(timezone_name: str | None = None) -> tuple[str, ZoneInfo]:
    """Return a validated IANA timezone, falling back safely to Jakarta."""
    requested = (timezone_name or os.getenv("AOI_TIMEZONE") or DEFAULT_TIMEZONE).strip()
    try:
        return requested, ZoneInfo(requested)
    except (ZoneInfoNotFoundError, ValueError):
        return DEFAULT_TIMEZONE, ZoneInfo(DEFAULT_TIMEZONE)


def local_now(now: datetime | None = None, timezone_name: str | None = None) -> datetime:
    _name, tz = configured_timezone(timezone_name)
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def parse_timestamp(value: Any, timezone_name: str | None = None) -> datetime | None:
    """Parse epoch seconds/milliseconds or an ISO timestamp without guessing.

    A naive ISO timestamp has no source timezone and therefore remains unknown.
    Numeric values above the epoch-seconds range are treated as milliseconds.
    """
    _name, tz = configured_timezone(timezone_name)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return None
        return value.astimezone(tz)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        numeric = float(value)
        if abs(numeric) > 100_000_000_000:
            numeric /= 1000.0
        try:
            return datetime.fromtimestamp(numeric, tz=timezone.utc).astimezone(tz)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(tz)


def _date_in_months(anchor: date, delta: int) -> date:
    month_index = anchor.year * 12 + anchor.month - 1 + delta
    year, month0 = divmod(month_index, 12)
    month = month0 + 1
    day = min(anchor.day, (date(year + (month == 12), (month % 12) + 1, 1) - timedelta(days=1)).day)
    return date(year, month, day)


def resolve_relative_date(
    text: str,
    anchor_timestamp: Any,
    timezone_name: str | None = None,
) -> dict[str, str] | None:
    """Resolve a supported relative date against the original message time.

    Returns None when the statement has no usable source timestamp or no
    supported relative date expression. No retrieval-time fallback is used.
    """
    anchor = parse_timestamp(anchor_timestamp, timezone_name)
    if anchor is None:
        return None
    lower = re.sub(r"\s+", " ", (text or "").lower())
    offset: int | None = None
    expression = ""
    month_offset: int | None = None
    period_start: date | None = None
    period_end: date | None = None
    precision = "day"

    week_period = re.search(r"\b(minggu lalu|last week|minggu depan|next week)\b", lower, flags=re.I)
    if week_period:
        current_week_start = anchor.date() - timedelta(days=anchor.weekday())
        if week_period.group(1) in {"minggu lalu", "last week"}:
            period_start = current_week_start - timedelta(days=7)
        else:
            period_start = current_week_start + timedelta(days=7)
        period_end = period_start + timedelta(days=6)
        expression = week_period.group(1)
        precision = "week"

    month_amount = None if period_start else re.search(
        r"\b(\d+|satu|dua|tiga|empat|lima|one|two|three|four|five)\s+(bulan|months?)\s+(lalu|yang lalu|ago|lagi|ke depan|from now|later)\b",
        lower,
        flags=re.I,
    )
    if month_amount:
        word = month_amount.group(1)
        amount = int(word) if word.isdigit() else _NUMBER_WORDS[word]
        if 1 <= amount <= 120:
            direction = -1 if month_amount.group(3) in {"lalu", "yang lalu", "ago"} else 1
            target = _date_in_months(anchor.date(), direction * amount).replace(day=1)
            next_month = _date_in_months(target, 1).replace(day=1)
            period_start, period_end = target, next_month - timedelta(days=1)
            expression = month_amount.group(0)
            precision = "month"

    month_period = None if period_start else re.search(
        r"\b(bulan lalu|bulan kemarin|last month|bulan depan|next month)\b", lower, flags=re.I
    )
    if month_period:
        month_offset = -1 if month_period.group(1) in {"bulan lalu", "bulan kemarin", "last month"} else 1
        target = _date_in_months(anchor.date(), month_offset).replace(day=1)
        next_month = _date_in_months(target, 1).replace(day=1)
        period_start, period_end = target, next_month - timedelta(days=1)
        expression = month_period.group(1)
        precision = "month"

    if period_start is not None:
        return {
            "date": period_start.isoformat(),
            "date_end": (period_end or period_start).isoformat(),
            "precision": precision,
            "expression": expression,
            "anchor": anchor.isoformat(timespec="seconds"),
        }

    fixed = (
        (r"\b(kemarin lusa|two days ago)\b", -2),
        (r"\b(three days ago)\b", -3),
        (r"\b(lusa|day after tomorrow)\b", 2),
        (r"\b(besok|tomorrow)\b", 1),
        (r"\b(kemarin|yesterday)\b", -1),
        (r"\b(hari ini|today|sekarang|tadi pagi|tadi siang|tadi sore|tadi malam|nanti malam|earlier today|tadi|barusan)\b", 0),
        (r"\b(seminggu lalu|one week ago)\b", -7),
    )
    for pattern, days in fixed:
        found = re.search(pattern, lower, flags=re.I)
        if found:
            offset, expression = days, found.group(1)
            break

    if offset is None:
        # Next / upcoming weekday anchored to message time ("next Friday", "Jumat depan")
        _wd_map = {
            "senin": 0, "monday": 0,
            "selasa": 1, "tuesday": 1,
            "rabu": 2, "wednesday": 2,
            "kamis": 3, "thursday": 3,
            "jumat": 4, "jum'at": 4, "friday": 4,
            "sabtu": 5, "saturday": 5,
            "minggu": 6, "sunday": 6,
        }
        m_nwd = re.search(
            r"\bnext\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
            r"|\b(senin|selasa|rabu|kamis|jum'?at|sabtu|minggu)\s+depan\b",
            lower,
            flags=re.I,
        )
        if m_nwd:
            wd_tok = (m_nwd.group(1) or m_nwd.group(2) or "").lower()
            target_wd = _wd_map.get(wd_tok)
            if target_wd is not None:
                delta_days = (target_wd - anchor.weekday()) % 7
                if delta_days == 0:
                    delta_days = 7
                offset = delta_days
                expression = m_nwd.group(0)

    if offset is None:
        week_amount = re.search(
            r"\b(\d+|satu|dua|tiga|empat|lima|one|two|three|four|five)\s+(minggu|weeks?)\s+(lalu|yang lalu|ago)\b",
            lower,
            flags=re.I,
        )
        if week_amount:
            word = week_amount.group(1)
            amount = int(word) if word.isdigit() else _NUMBER_WORDS[word]
            if 1 <= amount <= 104:
                offset, expression = -7 * amount, week_amount.group(0)

    if offset is None:
        amount_match = re.search(
            r"\b(\d+|satu|dua|tiga|empat|lima|one|two|three|four|five)\s+(hari|days)\s+(lalu|yang lalu|ago)\b",
            lower,
            flags=re.I,
        )
        if amount_match:
            word = amount_match.group(1)
            amount = int(word) if word.isdigit() else _NUMBER_WORDS[word]
            if 1 <= amount <= 365:
                offset, expression = -amount, amount_match.group(0)

    if offset is not None:
        resolved = anchor.date() + timedelta(days=offset)
    else:
        return None
    return {
        "date": resolved.isoformat(),
        "date_end": resolved.isoformat(),
        "precision": precision,
        "expression": expression,
        "anchor": anchor.isoformat(timespec="seconds"),
    }


def relative_time_expression(
    event_timestamp: Any,
    reference_timestamp: datetime | None = None,
    *,
    language: str = "id",
    timezone_name: str | None = None,
) -> str:
    """Describe an event using local calendar boundaries, not elapsed hours."""
    event = parse_timestamp(event_timestamp, timezone_name)
    if event is None:
        return "waktu kita pernah bahas sebelumnya" if language == "id" else "we discussed it previously"
    now = local_now(reference_timestamp, timezone_name)
    event_date, today = event.date(), now.date()
    day_delta = (today - event_date).days
    if day_delta < 0:
        ahead = -day_delta
        if language == "id":
            return "besok" if ahead == 1 else "lusa" if ahead == 2 else f"{ahead} hari lagi"
        return "tomorrow" if ahead == 1 else "the day after tomorrow" if ahead == 2 else f"in {ahead} days"
    if day_delta == 0:
        if event > now:
            return "nanti hari ini" if language == "id" else "later today"
        if language == "id":
            if event.hour < 10:
                return "tadi pagi"
            if event.hour < 14:
                return "tadi siang"
            if event.hour < 18:
                return "tadi sore"
            return "tadi malam"
        if event.hour < 12:
            return "earlier this morning"
        if event.hour < 17:
            return "earlier this afternoon"
        return "earlier this evening"
    if day_delta == 1:
        if language == "id":
            period = " pagi" if event.hour < 10 else " siang" if event.hour < 14 else " sore" if event.hour < 18 else " malam"
            return "kemarin" + period
        return "yesterday" + (" morning" if event.hour < 12 else " afternoon" if event.hour < 17 else " evening")
    if day_delta == 2:
        return "dua hari lalu" if language == "id" else "two days ago"
    if day_delta < 7:
        return f"{day_delta} hari lalu" if language == "id" else f"{day_delta} days ago"
    this_week = today - timedelta(days=today.weekday())
    event_week = event_date - timedelta(days=event_date.weekday())
    week_delta = (this_week - event_week).days // 7
    if day_delta <= 13 and week_delta <= 1:
        return "minggu lalu" if language == "id" else "last week"
    month_delta = (today.year - event_date.year) * 12 + today.month - event_date.month
    if 0 < month_delta < 12 and day_delta >= 28:
        if month_delta == 1:
            return "bulan lalu" if language == "id" else "last month"
        return f"{month_delta} bulan lalu" if language == "id" else f"{month_delta} months ago"
    if day_delta < 60:
        weeks = max(2, day_delta // 7)
        return "beberapa minggu lalu" if language == "id" and weeks < 5 else f"{weeks} minggu lalu" if language == "id" else "several weeks ago" if weeks < 5 else f"{weeks} weeks ago"
    if language == "id":
        return f"{event_date.day} {_ID_MONTHS[event_date.month - 1]} {event_date.year}"
    return f"{_EN_MONTHS[event_date.month - 1]} {event_date.day}, {event_date.year}"


def format_current_temporal_context(
    now: datetime | None = None,
    timezone_name: str | None = None,
) -> str:
    name, _tz = configured_timezone(timezone_name)
    current = local_now(now, name)
    tomorrow = current.date() + timedelta(days=1)
    return (
        f"Hari ini: {_ID_DAYS[current.weekday()]}, {current.day} {_ID_MONTHS[current.month - 1]} {current.year} "
        f"{current.strftime('%H:%M')} {name} | Besok: {_ID_DAYS[tomorrow.weekday()]}, "
        f"{tomorrow.day} {_ID_MONTHS[tomorrow.month - 1]} {tomorrow.year}"
    )


def format_message_timeline(
    messages: list[dict[str, Any]],
    now: datetime | None = None,
    *,
    timezone_name: str | None = None,
    limit: int = 12,
) -> str:
    """Return structured 3-dimension temporal metadata aligned by message position."""
    if not messages:
        return ""
    tz_name, _tz = configured_timezone(timezone_name)
    current = local_now(now, tz_name)
    start = max(0, len(messages) - max(1, min(limit, 24)))
    lines: list[str] = []
    for index in range(start, len(messages)):
        item = messages[index]
        raw_ts = item.get("created_at_ms", item.get("createdAt", item.get("created_at")))
        updated_ts = item.get("updated_at_ms", item.get("updatedAt", item.get("updated_at")))
        recorded_ts = item.get("recorded_at_ms", item.get("recorded_at"))
        msg_tz = str(item.get("timezone") or tz_name)
        env = analyze_message_temporality(
            str(item.get("content") or ""),
            message_timestamp=raw_ts,
            processing_timestamp=current,
            timezone_name=msg_tz,
            recorded_timestamp=recorded_ts,
            updated_timestamp=updated_ts,
        )
        role = "user" if item.get("role") == "user" else "Friday"
        if env["message_time_local"] is None:
            when = "unknown (waktu asli tidak tersedia; jangan mengarang tanggal)"
        else:
            when = f"{env['message_time_local']} ({env['relative_to_processing']})"
        event_part = f"Event time: {env['event_time_label']}"
        extra = ""
        if env["updated_time_utc"]:
            extra += f" | Edited: {env['updated_time_utc']}"
        if env["recorded_time_utc"] and env["recorded_time_utc"] != env["message_time_utc"]:
            extra += f" | Recorded: {env['recorded_time_utc']}"
        lines.append(f"{index + 1}. {role} | [Message sent: {when}] | [{event_part}]{extra}")
    return (
        f"MESSAGE TIMELINE [Processing time: {current.strftime('%Y-%m-%d %H:%M %Z')}] "
        "(metadata aligned to messages by 1-based position; Message Time != Event Time != Processing Time; "
        "NEVER describe an older message/event as having just happened today, NEVER fabricate an exact event date when "
        "Event time is unknown, and ALWAYS resolve relative words like 'besok'/'kemarin' against the message's own sent date):\n"
        + "\n".join(lines)
    )


_COORD_RE = re.compile(
    r"(?P<lat>-?\d{1,2}\.\d{2,6})\s*[,;/\s]\s*(?P<lon>-?\d{1,3}\.\d{2,6})"
)
_FUTURE_HOURS_RE = re.compile(
    r"\b(?:(?:for\s+)?(?:the\s+)?next|upcoming|dalam|selama|untuk)\s+(?P<n>\d{1,3})\s*(?:hours?|hrs?|h|jam)\b"
    r"|\b(?P<n2>\d{1,3})\s*(?:hours?|hrs?|jam)\s+(?:ke\s+depan|mendatang|from\s+now|ahead)\b",
    re.I,
)
_PAST_HOURS_RE = re.compile(
    r"\b(?:(?:for\s+)?(?:the\s+)?last|past|previous)\s+(?P<n>\d{1,3})\s*(?:hours?|hrs?|h|jam)\b"
    r"|\b(?P<n2>\d{1,3})\s*(?:hours?|hrs?|jam)\s+(?:terakhir|lalu|yang\s+lalu|ago)\b",
    re.I,
)
_FUTURE_DAYS_RE = re.compile(
    r"\b(?:(?:for\s+)?(?:the\s+)?next|upcoming)\s+(?P<n>\d{1,2})\s*(?:days?|hari)\b"
    r"|\b(?P<n2>\d{1,2})\s*(?:days?|hari)\s+(?:ke\s+depan|mendatang|ahead)\b",
    re.I,
)
_PAST_DAYS_RE = re.compile(
    r"\b(?:(?:for\s+)?(?:the\s+)?last|past|previous)\s+(?P<n>\d{1,2})\s*(?:days?|hari)\b"
    r"|\b(?P<n2>\d{1,2})\s*(?:days?|hari)\s+(?:terakhir|lalu|yang\s+lalu|ago)\b",
    re.I,
)


def extract_coordinates(text: str) -> tuple[float, float] | None:
    """Extract a valid (latitude, longitude) pair from free text if present."""
    for m in _COORD_RE.finditer(text or ""):
        try:
            lat = float(m.group("lat"))
            lon = float(m.group("lon"))
        except ValueError:
            continue
        if -85.0 <= lat <= 85.0 and -180.0 <= lon <= 180.0:
            return lat, lon
    return None


def parse_local_or_iso(value: Any, timezone_name: str | None = None) -> datetime | None:
    """Parse an ISO 8601 timestamp into the configured local timezone (naive assumes local)."""
    if isinstance(value, datetime):
        _name, tz = configured_timezone(timezone_name)
        return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    _name, tz = configured_timezone(timezone_name)
    return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(tz)


def classify_window_relation(
    start: datetime,
    end: datetime,
    *,
    now: datetime | None = None,
    timezone_name: str | None = None,
    grace_minutes: int = 15,
) -> str:
    """Classify a time window relative to `now`: future | active_now | past | invalid_inverted."""
    _name, tz = configured_timezone(timezone_name)
    current = local_now(now, _name)
    s = start.astimezone(tz)
    e = end.astimezone(tz)
    if e < s:
        return "invalid_inverted"
    if e < current - timedelta(minutes=grace_minutes):
        return "past"
    if s >= current - timedelta(minutes=grace_minutes):
        return "future"
    return "active_now"


def resolve_time_window(
    text: str,
    *,
    now: datetime | None = None,
    timezone_name: str | None = None,
) -> dict[str, Any] | None:
    """Resolve explicit relative time windows (e.g. 'next 24 hours', 'yesterday', 'last 12 hours').

    Always anchors to `local_now(now, timezone_name)` (default `Asia/Jakarta`) and provides both
    local ISO timestamps and UTC ISO timestamps so external APIs never receive mis-shifted windows.
    """
    tz_name, tz = configured_timezone(timezone_name)
    current = local_now(now, tz_name)
    raw = " ".join((text or "").split())
    low = raw.casefold()

    def _pack(start_dt: datetime, end_dt: datetime, relation: str, expr: str, data_kind: str) -> dict[str, Any]:
        s_loc = start_dt.astimezone(tz)
        e_loc = end_dt.astimezone(tz)
        return {
            "timezone": tz_name,
            "expression": expr,
            "relation": relation,
            "data_kind": data_kind,  # "forecast" | "historical_observation" | "mixed"
            "start_local": s_loc.isoformat(timespec="seconds"),
            "end_local": e_loc.isoformat(timespec="seconds"),
            "start_utc": s_loc.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "end_utc": e_loc.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "now_local": current.isoformat(timespec="seconds"),
        }

    m = _FUTURE_HOURS_RE.search(low)
    if m:
        hrs = max(1, min(int(m.group("n") or m.group("n2")), 168))
        return _pack(current, current + timedelta(hours=hrs), "future", m.group(0), "forecast")

    m = _PAST_HOURS_RE.search(low)
    if m:
        hrs = max(1, min(int(m.group("n") or m.group("n2")), 168))
        return _pack(current - timedelta(hours=hrs), current, "past", m.group(0), "historical_observation")

    m = _FUTURE_DAYS_RE.search(low)
    if m:
        days = max(1, min(int(m.group("n") or m.group("n2")), 14))
        return _pack(current, current + timedelta(days=days), "future", m.group(0), "forecast")

    m = _PAST_DAYS_RE.search(low)
    if m:
        days = max(1, min(int(m.group("n") or m.group("n2")), 14))
        return _pack(current - timedelta(days=days), current, "past", m.group(0), "historical_observation")

    if re.search(r"\b(kemarin|yesterday)\b", low):
        yday = current.date() - timedelta(days=1)
        s_dt = datetime(yday.year, yday.month, yday.day, 0, 0, tzinfo=tz)
        e_dt = datetime(yday.year, yday.month, yday.day, 23, 59, tzinfo=tz)
        return _pack(s_dt, e_dt, "past", "yesterday", "historical_observation")

    if re.search(r"\b(besok\s+pagi|tomorrow\s+morning)\b", low):
        tmr = current.date() + timedelta(days=1)
        return _pack(
            datetime(tmr.year, tmr.month, tmr.day, 5, 0, tzinfo=tz),
            datetime(tmr.year, tmr.month, tmr.day, 11, 0, tzinfo=tz),
            "future",
            "tomorrow_morning",
            "forecast",
        )

    if re.search(r"\b(besok\s+siang|tomorrow\s+(?:noon|midday))\b", low):
        tmr = current.date() + timedelta(days=1)
        return _pack(
            datetime(tmr.year, tmr.month, tmr.day, 11, 0, tzinfo=tz),
            datetime(tmr.year, tmr.month, tmr.day, 15, 0, tzinfo=tz),
            "future",
            "tomorrow_midday",
            "forecast",
        )

    if re.search(r"\b(besok\s+sore|tomorrow\s+afternoon)\b", low):
        tmr = current.date() + timedelta(days=1)
        return _pack(
            datetime(tmr.year, tmr.month, tmr.day, 15, 0, tzinfo=tz),
            datetime(tmr.year, tmr.month, tmr.day, 18, 30, tzinfo=tz),
            "future",
            "tomorrow_afternoon",
            "forecast",
        )

    if re.search(r"\b(besok\s+(?:malam|malem)|tomorrow\s+(?:night|evening))\b", low):
        tmr = current.date() + timedelta(days=1)
        return _pack(
            datetime(tmr.year, tmr.month, tmr.day, 18, 0, tzinfo=tz),
            datetime(tmr.year, tmr.month, tmr.day, 23, 59, tzinfo=tz),
            "future",
            "tomorrow_night",
            "forecast",
        )

    if re.search(r"\b(besok|tomorrow)\b", low):
        tmr = current.date() + timedelta(days=1)
        s_dt = datetime(tmr.year, tmr.month, tmr.day, 0, 0, tzinfo=tz)
        e_dt = datetime(tmr.year, tmr.month, tmr.day, 23, 59, tzinfo=tz)
        return _pack(s_dt, e_dt, "future", "tomorrow", "forecast")

    if re.search(r"\b(lusa|day after tomorrow)\b", low):
        d2 = current.date() + timedelta(days=2)
        s_dt = datetime(d2.year, d2.month, d2.day, 0, 0, tzinfo=tz)
        e_dt = datetime(d2.year, d2.month, d2.day, 23, 59, tzinfo=tz)
        return _pack(s_dt, e_dt, "future", "day_after_tomorrow", "forecast")

    if re.search(r"\b(akhir\s+pekan|weekend|this\s+weekend)\b", low):
        days_until_sat = (5 - current.weekday()) % 7
        sat = current.date() + timedelta(days=days_until_sat)
        sun = sat + timedelta(days=1)
        s_dt = max(current, datetime(sat.year, sat.month, sat.day, 0, 0, tzinfo=tz))
        e_dt = datetime(sun.year, sun.month, sun.day, 23, 59, tzinfo=tz)
        return _pack(s_dt, e_dt, "future", "weekend", "forecast")

    if re.search(r"\b(setelah\s+magh?rib|abis\s+magh?rib|habis\s+magh?rib|ba'?da\s+magh?rib)\b", low):
        s_dt = max(current, datetime(current.year, current.month, current.day, 18, 0, tzinfo=tz))
        e_dt = datetime(current.year, current.month, current.day, 21, 0, tzinfo=tz)
        if e_dt <= current:
            tmr = current.date() + timedelta(days=1)
            s_dt = datetime(tmr.year, tmr.month, tmr.day, 18, 0, tzinfo=tz)
            e_dt = datetime(tmr.year, tmr.month, tmr.day, 21, 0, tzinfo=tz)
        return _pack(s_dt, e_dt, "future", "after_maghrib", "forecast")

    if re.search(r"\b(dini\s+hari|early\s+morning|subuh)\b", low):
        target_d = current.date() if current.hour < 5 else (current.date() + timedelta(days=1))
        s_dt = max(current, datetime(target_d.year, target_d.month, target_d.day, 0, 0, tzinfo=tz))
        e_dt = datetime(target_d.year, target_d.month, target_d.day, 5, 0, tzinfo=tz)
        return _pack(s_dt, e_dt, "future", "dini_hari", "forecast")

    if re.search(r"\b(nanti\s+siang|siang\s+ini|this\s+(?:noon|midday))\b", low):
        s_dt = max(current, datetime(current.year, current.month, current.day, 11, 0, tzinfo=tz))
        e_dt = datetime(current.year, current.month, current.day, 15, 0, tzinfo=tz)
        if e_dt > current:
            return _pack(s_dt, e_dt, "future", "midday", "forecast")

    if re.search(r"\b(sore\s+ini|nanti\s+sore|this\s+afternoon)\b", low):
        s_dt = max(current, datetime(current.year, current.month, current.day, 15, 0, tzinfo=tz))
        e_dt = datetime(current.year, current.month, current.day, 18, 30, tzinfo=tz)
        if e_dt > current:
            return _pack(s_dt, e_dt, "future", "afternoon", "forecast")

    if re.search(r"\b(malam\s+ini|nanti\s+malam|nanti\s+malem|tonight|this\s+evening)\b", low):
        s_dt = max(current, datetime(current.year, current.month, current.day, 18, 0, tzinfo=tz))
        e_dt = datetime(current.year, current.month, current.day, 23, 59, tzinfo=tz)
        if e_dt <= current:
            e_dt = current + timedelta(hours=6)
        return _pack(s_dt, e_dt, "future", "tonight", "forecast")

    # Explicit clock hour expression: e.g. "jam 6", "jam 18.00", "pukul 19:30", "at 6 pm"
    hm = re.search(r"\b(?:jam|pukul|at|sekitar)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(pagi|siang|sore|malam|malem|am|pm)?\b", low)
    if hm:
        hr = int(hm.group(1))
        mn = int(hm.group(2) or 0)
        mer = (hm.group(3) or "").lower()
        if 0 <= hr <= 23 and 0 <= mn <= 59:
            if mer in {"sore", "malam", "malem", "pm"} and 1 <= hr < 12:
                hr += 12
            elif mer == "siang" and 1 <= hr <= 4:
                hr += 12
            elif mer == "am" and hr == 12:
                hr = 0
            elif not mer and 1 <= hr <= 11:
                # Smart AM/PM disambiguation against current local hour:
                # If morning slot already passed today and evening slot (hr+12) is upcoming, choose evening.
                candidate_am = datetime(current.year, current.month, current.day, hr, mn, tzinfo=tz)
                candidate_pm = datetime(current.year, current.month, current.day, hr + 12, mn, tzinfo=tz)
                if candidate_am < current and candidate_pm >= current:
                    hr += 12
            s_dt = datetime(current.year, current.month, current.day, hr, mn, tzinfo=tz)
            e_dt = s_dt + timedelta(hours=2)
            rel = "future" if e_dt >= current else "past"
            if rel == "future":
                return _pack(s_dt, e_dt, "future", hm.group(0), "forecast")

    return None


def normalize_weather_window(
    user_message: str,
    arguments: dict[str, Any],
    *,
    now: datetime | None = None,
    timezone_name: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate and auto-correct weather tool window arguments against local time.

    Prevents false `past_window` failures when the user asks for a future window
    (e.g. 'next 24 hours') and the LLM emits a rounded-down or timezone-shifted timestamp.
    Also detects genuine historical requests and sets `historical_mode=True` so the caller
    can switch to historical observations instead of failing.
    """
    tz_name, tz = configured_timezone(timezone_name)
    current = local_now(now, tz_name)
    args = dict(arguments or {})
    meta: dict[str, Any] = {
        "timezone": tz_name,
        "now_local": current.isoformat(timespec="seconds"),
        "corrected": False,
        "correction_reason": None,
        "relation": "future",
        "data_kind": "forecast",
    }

    # Extract explicit coordinates if present in user message and not already provided
    coords = extract_coordinates(user_message)
    if coords and args.get("latitude") is None and args.get("longitude") is None:
        args["latitude"], args["longitude"] = coords

    resolved = resolve_time_window(user_message, now=current, timezone_name=tz_name)
    if resolved is not None:
        meta["resolved_expression"] = resolved["expression"]
        meta["relation"] = resolved["relation"]
        meta["data_kind"] = resolved["data_kind"]
        if resolved["relation"] == "past":
            args["window_start"] = resolved["start_local"]
            args["window_end"] = resolved["end_local"]
            args["historical_mode"] = True
            meta["corrected"] = True
            meta["correction_reason"] = "switched_to_historical_observations_for_past_window"
            return args, meta
        # Future or active window requested by user: always trust resolved local window over drifted LLM timestamps
        old_start = args.get("window_start")
        old_end = args.get("window_end")
        if old_start != resolved["start_local"] or old_end != resolved["end_local"]:
            meta["corrected"] = True
            meta["correction_reason"] = "aligned_relative_future_window_to_local_now"
        args["window_start"] = resolved["start_local"]
        args["window_end"] = resolved["end_local"]
        return args, meta

    # No explicit relative phrase; validate any LLM-supplied window_start/window_end
    ws = parse_local_or_iso(args.get("window_start"), tz_name)
    we = parse_local_or_iso(args.get("window_end"), tz_name)
    if ws is not None and we is not None:
        relation = classify_window_relation(ws, we, now=current, timezone_name=tz_name)
        meta["relation"] = relation
        if relation == "invalid_inverted":
            args["window_start"] = current.isoformat(timespec="seconds")
            args["window_end"] = (current + timedelta(hours=24)).isoformat(timespec="seconds")
            meta["corrected"] = True
            meta["correction_reason"] = "repaired_inverted_window_to_next_24h"
        elif relation == "active_now":
            # Start was slightly in the past (e.g. top of hour) while end is still in the future
            args["window_start"] = current.isoformat(timespec="seconds")
            args["window_end"] = we.isoformat(timespec="seconds")
            meta["corrected"] = True
            meta["correction_reason"] = "clamped_active_window_start_to_now"
            meta["relation"] = "future"
        elif relation == "past":
            args["historical_mode"] = True
            meta["data_kind"] = "historical_observation"
            meta["corrected"] = True
            meta["correction_reason"] = "past_window_routed_to_historical_observations"
    elif ws is not None and we is None:
        # Single start timestamp within 60 minutes before now (e.g. hour rounding) -> clamp to now
        if current - timedelta(minutes=60) <= ws < current:
            args["window_start"] = current.isoformat(timespec="seconds")
            meta["corrected"] = True
            meta["correction_reason"] = "clamped_recent_start_timestamp_to_now"
    return args, meta


_CANCELLED_EVENT_RE = re.compile(
    r"\b(batal|dibatalkan|gak\s+jadi|ga\s+jadi|nggak\s+jadi|cancel(?:led|ed)?|postponed\s+indefinitely)\b",
    re.I,
)
_REPORTED_PAST_RE = re.compile(
    r"\b(baru\s+(?:lulus|selesai|kelar|beres|dapet|dapat)|udah\s+(?:lulus|selesai|kelar|beres)|"
    r"sudah\s+(?:lulus|selesai|kelar|beres)|just\s+(?:passed|finished|graduated|completed)|passed\s+my)\b",
    re.I,
)
_EXPLICIT_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")


def analyze_message_temporality(
    text: str,
    *,
    message_timestamp: Any,
    processing_timestamp: datetime | None = None,
    timezone_name: str | None = None,
    recorded_timestamp: Any = None,
    updated_timestamp: Any = None,
) -> dict[str, Any]:
    """Separate Message Time, Event Time, and Processing Time without fabricating precision.

    Key invariants:
    - Processing Time is NEVER substituted for Message Time or Event Time.
    - If `message_timestamp` is missing/unparseable, `message_time_utc` stays None.
    - Relative expressions in `text` are resolved strictly against `message_timestamp`.
    - Statements like "Gw baru lulus sempro" (no explicit date) produce
      `event_time_start = None` and `event_status = "reported_only_unknown_event_date"`
      so Friday reports *when the user shared it* without inventing the event date.
    """
    tz_name, _tz = configured_timezone(timezone_name)
    proc_dt = local_now(processing_timestamp, tz_name)
    msg_dt = parse_timestamp(message_timestamp, tz_name)
    rec_dt = parse_timestamp(recorded_timestamp, tz_name) if recorded_timestamp is not None else None
    upd_dt = parse_timestamp(updated_timestamp, tz_name) if updated_timestamp is not None else None

    # Voice messages: if recorded_timestamp exists and message_timestamp is missing, anchor to recorded_timestamp
    anchor_dt = rec_dt or msg_dt
    raw = (text or "").strip()

    event_start: str | None = None
    event_end: str | None = None
    event_precision = "unknown"
    event_status = "unknown"
    temporal_confidence = "unknown"
    temporal_source = "unknown"
    resolved_expr: str | None = None

    # 1. Explicit ISO date in text (e.g. 2026-12-14)
    m_iso = _EXPLICIT_ISO_DATE_RE.search(raw)
    if m_iso:
        event_start = m_iso.group(1)
        event_end = m_iso.group(1)
        event_precision = "day"
        temporal_confidence = "high"
        temporal_source = "explicit_user_statement"
        resolved_expr = m_iso.group(1)
    elif anchor_dt is not None:
        # 2. Relative date resolved strictly against the originating message timestamp!
        rel = resolve_relative_date(raw, anchor_dt, timezone_name=tz_name)
        if rel is not None:
            event_start = rel["date"]
            event_end = rel["date_end"]
            event_precision = rel["precision"]
            resolved_expr = rel["expression"]
            temporal_confidence = "high" if event_precision == "day" else "medium"
            temporal_source = "relative_resolved_from_message_time"

    # 3. Classify event status relative to Processing Time (today)
    if _CANCELLED_EVENT_RE.search(raw):
        event_status = "cancelled"
    elif event_start is not None:
        try:
            ev_d = date.fromisoformat(event_start)
            ev_end_d = date.fromisoformat(event_end or event_start)
            today_d = proc_dt.date()
            if ev_end_d < today_d:
                # If the message itself was in the past and planned a future date that has now passed:
                if anchor_dt is not None and ev_d > anchor_dt.date():
                    event_status = "elapsed_plan"
                else:
                    event_status = "past_known_date"
            elif ev_d > today_d:
                event_status = "future_planned"
            else:
                event_status = "current_today"
        except ValueError:
            event_status = "unknown"
    elif anchor_dt is not None and _REPORTED_PAST_RE.search(raw):
        # Critical Sempro rule: user reported a completed milestone without stating exact date
        event_status = "reported_only_unknown_event_date"
        temporal_confidence = "medium"
        temporal_source = "reported_without_exact_event_date"
    elif anchor_dt is not None:
        event_status = "unanchored_statement"
        temporal_confidence = "low"
        temporal_source = "message_time_only"

    days_since_msg = (proc_dt.date() - msg_dt.date()).days if msg_dt is not None else None
    rel_to_proc = (
        relative_time_expression(msg_dt, proc_dt, timezone_name=tz_name)
        if msg_dt is not None
        else "waktu asli tidak tersedia"
    )

    if event_start is not None:
        range_str = event_start if (not event_end or event_end == event_start) else f"{event_start}..{event_end}"
        via = f" via '{resolved_expr}'" if resolved_expr else ""
        event_label = f"{range_str} ({event_status}{via})"
    elif event_status == "reported_only_unknown_event_date" and msg_dt is not None:
        event_label = f"unknown (reported on {msg_dt.date().isoformat()}; exact event date NOT stated)"
    elif event_status == "cancelled":
        event_label = "cancelled / no longer current"
    else:
        event_label = "unknown"

    return {
        "message_time_utc": msg_dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if msg_dt else None,
        "message_time_local": msg_dt.strftime("%Y-%m-%d %H:%M %Z") if msg_dt else None,
        "timezone": tz_name,
        "recorded_time_utc": rec_dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if rec_dt else None,
        "updated_time_utc": upd_dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if upd_dt else None,
        "event_time_start": event_start,
        "event_time_end": event_end,
        "event_time_precision": event_precision,
        "event_status": event_status,
        "event_time_label": event_label,
        "valid_from": event_start,
        "valid_until": event_end if event_status in ("future_planned", "current_today", "elapsed_plan") else None,
        "processing_time_utc": proc_dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "processing_time_local": proc_dt.strftime("%Y-%m-%d %H:%M %Z"),
        "days_since_message": days_since_msg,
        "relative_to_processing": rel_to_proc,
        "temporal_confidence": temporal_confidence,
        "temporal_source": temporal_source,
        "resolved_expression": resolved_expr,
    }


def format_memory_temporal_block(
    entries: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    timezone_name: str | None = None,
) -> str:
    """Format recalled memories/messages with explicit Message Time, Event Time, and Processing Time."""
    if not entries:
        return ""
    tz_name, _tz = configured_timezone(timezone_name)
    proc_dt = local_now(now, tz_name)
    blocks: list[str] = []
    for item in entries:
        info = str(item.get("summary") or item.get("fact") or item.get("content") or "").strip()
        if not info:
            continue
        msg_ts = item.get("source_timestamp") or item.get("first_mentioned_at") or item.get("created_at") or item.get("created_at_ms")
        env = analyze_message_temporality(info, message_timestamp=msg_ts, processing_timestamp=proc_dt, timezone_name=tz_name)
        sent_str = (
            f"{env['message_time_local']} ({env['relative_to_processing']})"
            if env["message_time_local"]
            else "unknown (original timestamp unavailable)"
        )
        ev_str = str(item.get("valid_from") or "") or env["event_time_label"]
        status_tag = str(item.get("status") or env["event_status"])
        blocks.append(
            f"[Message sent: {sent_str}]\n"
            f"[Event time: {ev_str} | status={status_tag}]\n"
            f"[Information: {info[:360]}]"
        )
    if not blocks:
        return ""
    return (
        f"## TEMPORAL MEMORY CONTEXT [Processing time: {proc_dt.strftime('%Y-%m-%d %H:%M %Z')}]\n"
        "Treat each block as historical evidence anchored to its Message sent time. "
        "NEVER report an older memory as if it just happened today, and NEVER invent an exact event date when Event time is unknown.\n"
        + "\n\n".join(blocks)
    )
