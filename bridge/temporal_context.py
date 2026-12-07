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
        r"\b(bulan lalu|last month|bulan depan|next month)\b", lower, flags=re.I
    )
    if month_period:
        month_offset = -1 if month_period.group(1) in {"bulan lalu", "last month"} else 1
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
        (r"\b(lusa|day after tomorrow)\b", 2),
        (r"\b(besok|tomorrow)\b", 1),
        (r"\b(kemarin lusa|three days ago)\b", -2),
        (r"\b(kemarin|yesterday)\b", -1),
        (r"\b(hari ini|today)\b", 0),
        (r"\b(seminggu lalu|one week ago)\b", -7),
    )
    for pattern, days in fixed:
        found = re.search(pattern, lower, flags=re.I)
        if found:
            offset, expression = days, found.group(1)
            break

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
    """Return compact timestamp metadata aligned by message position."""
    if not messages:
        return ""
    current = local_now(now, timezone_name)
    start = max(0, len(messages) - max(1, min(limit, 24)))
    lines: list[str] = []
    for index in range(start, len(messages)):
        item = messages[index]
        stamp = parse_timestamp(item.get("created_at_ms", item.get("createdAt", item.get("created_at"))), timezone_name)
        role = "user" if item.get("role") == "user" else "Friday"
        if stamp is None:
            when = "waktu asli tidak tersedia" if item.get("id") else "waktu asli tidak tersedia; ID pesan tidak ada"
        else:
            phrase = relative_time_expression(stamp, current, timezone_name=timezone_name)
            when = f"{stamp.strftime('%a %Y-%m-%d %H:%M %Z')} ({phrase})"
        lines.append(f"{index + 1}. {role}: {when}")
    return (
        "MESSAGE TIMELINE (metadata aligned to the conversation messages by 1-based position; "
        "do not reinterpret relative dates against retrieval time):\n" + "\n".join(lines)
    )
