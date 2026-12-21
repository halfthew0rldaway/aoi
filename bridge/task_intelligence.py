"""
Universal Natural-Language Todo, Reminder & Temporal Intelligence Engine for Friday / AOI.

Single canonical engine reused across:
- Friday Tools (`manage_pocketdock_tasks` for AOI Web Chat, Desktop Chat, Voice)
- Direct REST API (`/api/tasks/nl`, `/api/tasks/reminders/due`, `/api/tasks/{id}/snooze|complete`)
- Friday Desktop Notch & AOI Web UI

Design principles:
- Uses ONE canonical source of truth (`PocketDockRepository` + `OpsEngine` SQLite overlay).
- Authoritative server clock with Asia/Jakarta (WIB, UTC+7) default local timezone, stored as UTC epoch ms.
- Understands formal/informal Indonesian, English, and natural ID-EN code-switching without rigid commands.
- Never silently invents missing clock times or creates tasks from hypothetical / past conversations.
- Idempotent task creation (prevents duplicates) & per-thread conversational continuity ("yang tadi", "pindahin ke Sabtu").
"""

from __future__ import annotations

import calendar
import json
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from zoneinfo import ZoneInfo

    DEFAULT_TZ = ZoneInfo("Asia/Jakarta")
except Exception:
    DEFAULT_TZ = timezone(timedelta(hours=7))


# ── Constants & Lexical Patterns ──────────────────────────────────────────────

_DAY_NAMES: dict[str, int] = {
    "senin": 0, "monday": 0, "mon": 0,
    "selasa": 1, "tuesday": 1, "tue": 1,
    "rabu": 2, "wednesday": 2, "wed": 2,
    "kamis": 3, "thursday": 3, "thu": 3,
    "jumat": 4, "jum'at": 4, "friday": 4, "fri": 4,
    "sabtu": 5, "saturday": 5, "sat": 5,
    "minggu": 6, "ahad": 6, "sunday": 6, "sun": 6,
}

_DAY_TO_RRULE: dict[str, str] = {
    "senin": "MO", "monday": "MO", "mon": "MO",
    "selasa": "TU", "tuesday": "TU", "tue": "TU",
    "rabu": "WE", "wednesday": "WE", "wed": "WE",
    "kamis": "TH", "thursday": "TH", "thu": "TH",
    "jumat": "FR", "jum'at": "FR", "friday": "FR", "fri": "FR",
    "sabtu": "SA", "saturday": "SA", "sat": "SA",
    "minggu": "SU", "ahad": "SU", "sunday": "SU", "sun": "SU",
}

_MONTH_NAMES: dict[str, int] = {
    "januari": 1, "january": 1, "jan": 1,
    "februari": 2, "february": 2, "feb": 2,
    "maret": 3, "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "mei": 5, "may": 5,
    "juni": 6, "june": 6, "jun": 6,
    "juli": 7, "july": 7, "jul": 7,
    "agustus": 8, "august": 8, "agu": 8, "ags": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "oktober": 10, "october": 10, "okt": 10, "oct": 10,
    "november": 11, "nov": 11,
    "desember": 12, "december": 12, "des": 12, "dec": 12,
}

_ID_NUM_WORDS: dict[str, int] = {
    "satu": 1, "dua": 2, "tiga": 3, "empat": 4, "lima": 5,
    "enam": 6, "tujuh": 7, "delapan": 8, "sembilan": 9, "sepuluh": 10,
    "sebelas": 11, "dua belas": 12, "se": 1, "one": 1, "two": 2,
    "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "a": 1, "an": 1,
}

_HYPOTHETICAL_RE = re.compile(
    r"\b(kalau misalnya|misalnya nanti|seandainya|what if|suppose|hypothetically|just an example|contoh aja|cuma contoh)\b",
    re.I,
)
_PAST_ONLY_RE = re.compile(
    r"^\s*(?:kemarin|tadi pagi|minggu lalu|yesterday|last week)\s+(?:gw|gua|aku|saya|i)\s+(?:udah|sudah|already|did|paid|went|finished)\b",
    re.I,
)

_LIST_OVERDUE_RE = re.compile(
    r"\b(overdue|kelewat|terlewat|telat|lewat deadline|missed task|missed deadline|belum selesai.*lewat)\b",
    re.I,
)
_LIST_UPCOMING_RE = re.compile(
    r"\b(apa aja.*(?:besok|hari ini|minggu ini)|apa yang harus.*kerjain|deadline terdekat|jadwal.*minggu ini|"
    r"upcoming|what(?:'s| is) on my (?:todo|task|schedule)|summarize.*tasks?|ada (?:task|tugas|apa).*besok|"
    r"mana yang paling urgent|ada yang belum.*selesain|list.*(?:todo|task|reminder))\b",
    re.I,
)
_COMPLETE_RE = re.compile(
    r"\b(udah selesai|sudah selesai|udah kelar|sudah kelar|tandain done|tandai selesai|mark.*done|complete(?:d)?|"
    r"selesaikan|beresin|done\b|kelar\b)\b",
    re.I,
)
_DELETE_RE = re.compile(
    r"\b(hapus|delete|remove|batalin|cancel|buang)\b.*\b(task|todo|reminder|yang tadi|itu|sebelumnya)?\b",
    re.I,
)
_RESCHEDULE_RE = re.compile(
    r"\b(pindahin|pindahkan|geser|undur|tunda|postpone|reschedule|move|ganti jadwal|ubah jadwal|jangan besok)\b",
    re.I,
)
_PRIORITY_RE = re.compile(
    r"\b(tambahi?n? prioritas|naikin prioritas|set priority|jadikan urgent|prioritas tinggi|make.*high priority)\b",
    re.I,
)
_REMINDER_CUE_RE = re.compile(
    r"\b(ingetin|ingatkan|remind(?:\s+me)?|reminder|jangan lupa|jangan sampai lupa|don't forget|alert me)\b",
    re.I,
)
_TODO_CUE_RE = re.compile(
    r"\b(catetin|catet|catat|masukin\s+(?:ke\s+)?(?:todo|task|list)|add\s+(?:this\s+)?to\s+(?:my\s+)?(?:todo|tasks?)|"
    r"create\s+(?:a\s+)?(?:todo|task)|bikin\s+(?:todo|task|reminder)|todo|task\s+list)\b",
    re.I,
)
_OBLIGATION_CUE_RE = re.compile(
    r"\b((?:gw|gua|aku|saya|i)\s+(?:harus|perlu|mau|need\s+to|have\s+to|still\s+need\s+to|must)|"
    r"ada\s+(?:meeting|deadline|tugas|rapat|jadwal|ujian|interview|presentasi))\b",
    re.I,
)
_FOLLOWUP_REF_RE = re.compile(
    r"\b(yang tadi|task itu|itu|reminder sebelumnya|yang sebelumnya|sebelumnya|yang barusan|that one|that task)\b",
    re.I,
)

_CATEGORY_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    ("academic", re.compile(r"\b(dosen|kampus|kuliah|tugas|skripsi|laporan|ujian|assignment|lecturer|undira|kulon|semester)\b", re.I)),
    ("infra", re.compile(r"\b(vps|server|deploy|deployment|docker|service|aoi|github|database|backup|nginx|ssl|api)\b", re.I)),
    ("finance", re.compile(r"\b(bayar|internet|listrik|invoice|tagihan|transfer|bill|rent|kost|cicilan)\b", re.I)),
    ("shopping", re.compile(r"\b(beli|buy|order|thermal paste|belanja|checkout|tokopedia|shopee)\b", re.I)),
    ("work", re.compile(r"\b(meeting|rapat|client|follow\s*up|presentasi|project|sprint|kerja|work|office)\b", re.I)),
]


@dataclass
class TemporalResolution:
    due_at_ms: int | None = None
    reminder_at_ms: int | None = None
    has_date: bool = False
    has_time: bool = False
    ambiguity: str | None = None  # "missing_time" | "ambiguous_ampm" | None
    recurrence: str | None = None  # "daily" | "weekdays" | "weekly:mon" | "biweekly" | "monthly:15" | "weekend" | RFC-5545
    reminder_offset_min: int | None = None
    reminder_offsets_min: list[int] = field(default_factory=list)
    matched_spans: list[str] = field(default_factory=list)
    local_iso: str | None = None


@dataclass
class ParsedTaskIntent:
    intent: str
    title: str = ""
    category: str = "general"
    priority: int = 2
    temporal: TemporalResolution = field(default_factory=TemporalResolution)
    reference_query: str = ""
    refers_to_previous: bool = False
    wants_reminder: bool = False
    confidence: float = 0.0
    needs_clarification: bool = False
    clarification_question: str | None = None
    raw_text: str = ""


# ── Phase 2: Authoritative Temporal Intelligence ──────────────────────────────

def _parse_num_token(tok: str) -> int | None:
    t = tok.strip().lower()
    if t.isdigit():
        return int(t)
    return _ID_NUM_WORDS.get(t)


def _next_weekday(base: datetime, target_wd: int, force_next_week: bool = False) -> datetime:
    days_ahead = (target_wd - base.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    elif force_next_week and days_ahead < 7:
        days_ahead += 7
    return base + timedelta(days=days_ahead)


def resolve_temporal_expression(
    text: str,
    *,
    now: datetime | None = None,
    tz: Any = DEFAULT_TZ,
    allow_period_defaults: bool = True,
) -> TemporalResolution:
    """
    Resolve Indonesian, English, and code-switched temporal expressions against an authoritative clock.
    Never invents a clock time when only a date ("besok ingetin gw") is given.
    """
    res = TemporalResolution()
    raw = text or ""
    low = raw.lower()
    now_local = (now or datetime.now(tz)).astimezone(tz)

    # 1. Recurrence extraction (single-day, weekday-range, multi-day, intervals, optional COUNT/UNTIL bounds)
    _day_pat = r"(?:senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|ahad|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)"
    _ordered_rrule_days = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
    m_rec_interval = re.search(
        r"\b(?:setiap|tiap|every)\s+(\d{1,2}|dua|tiga|empat|lima|enam|two|three|four|five|six)\s+"
        r"(hari|days?|minggu|weeks?|bulan|months?|jam|hours?)\b",
        low,
    )
    m_rec_range = re.search(
        rf"\b(?:setiap|tiap|every)\s+(?:hari\s+)?({_day_pat})\s*(?:sampai(?:\s+dengan)?|s\.?d\.?|hingga|to|-|–)\s*({_day_pat})\b",
        low,
    )
    m_rec_multiday = re.search(
        rf"\b(?:setiap|tiap|every)\s+(?:hari\s+)?({_day_pat}(?:\s*(?:,|dan|and|&)\s*{_day_pat})+)\b",
        low,
    )
    if m_rec_interval:
        ival = _parse_num_token(m_rec_interval.group(1)) or 1
        unit = m_rec_interval.group(2)
        if unit.startswith(("minggu", "week")) and ival == 2:
            res.recurrence = "biweekly"
        elif unit.startswith(("hari", "day")):
            res.recurrence = "daily" if ival == 1 else f"FREQ=DAILY;INTERVAL={ival}"
        elif unit.startswith(("minggu", "week")):
            res.recurrence = f"FREQ=WEEKLY;INTERVAL={ival}"
        elif unit.startswith(("bulan", "month")):
            res.recurrence = "monthly" if ival == 1 else f"FREQ=MONTHLY;INTERVAL={ival}"
        elif unit.startswith(("jam", "hour")):
            res.recurrence = f"FREQ=HOURLY;INTERVAL={ival}"
        res.matched_spans.append(m_rec_interval.group(0))
    elif m_rec_range:
        c_start = _DAY_TO_RRULE.get(m_rec_range.group(1))
        c_end = _DAY_TO_RRULE.get(m_rec_range.group(2))
        if c_start and c_end:
            i_start = _ordered_rrule_days.index(c_start)
            i_end = _ordered_rrule_days.index(c_end)
            codes: list[str] = []
            idx_cur = i_start
            for _ in range(7):
                codes.append(_ordered_rrule_days[idx_cur])
                if idx_cur == i_end:
                    break
                idx_cur = (idx_cur + 1) % 7
            res.recurrence = f"FREQ=WEEKLY;BYDAY={','.join(codes)}"
            res.matched_spans.append(m_rec_range.group(0))
    elif m_rec_multiday:
        raw_days = re.findall(_day_pat, m_rec_multiday.group(1))
        codes: list[str] = []
        for d in raw_days:
            code = _DAY_TO_RRULE.get(d)
            if code and code not in codes:
                codes.append(code)
        if len(codes) >= 2:
            res.recurrence = f"FREQ=WEEKLY;BYDAY={','.join(codes)}"
            res.matched_spans.append(m_rec_multiday.group(0))
        elif len(codes) == 1:
            res.recurrence = f"weekly:{raw_days[0]}"
    elif re.search(r"\b(setiap\s+hari|tiap\s+hari|every\s+day|daily)\b", low):
        res.recurrence = "daily"
    elif re.search(r"\b(setiap\s+weekday|every\s+weekday|hari\s+kerja|weekdays)\b", low):
        res.recurrence = "weekdays"
    elif re.search(r"\b(setiap\s+weekend|every\s+weekend|akhir\s+pekan)\b", low):
        res.recurrence = "weekend"
    elif re.search(r"\b(setiap\s+2\s+minggu|every\s+(?:two|2)\s+weeks|biweekly)\b", low):
        res.recurrence = "biweekly"
    else:
        m_rec_day = re.search(
            r"\b(?:setiap|tiap|every)\s+(senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            low,
        )
        if m_rec_day:
            day_key = m_rec_day.group(1)
            res.recurrence = f"weekly:{day_key}"
        else:
            m_rec_dom = re.search(r"\b(?:setiap\s+tanggal|tiap\s+tanggal|tiap\s+tgl|every)\s+(\d{1,2})(?:st|nd|rd|th)?\b", low)
            if m_rec_dom:
                dom = max(1, min(31, int(m_rec_dom.group(1))))
                res.recurrence = f"monthly:{dom}"
            elif re.search(r"\b(setiap\s+bulan|tiap\s+bulan|every\s+month|monthly)\b", low):
                res.recurrence = "monthly"

    # Optional recurrence bounds ("5 kali", "for 4 times", "sampai akhir bulan")
    if res.recurrence:
        m_cnt = re.search(r"\b(?:selama\s+|for\s+)?(\d{1,3})\s*(?:kali|times)\b", low)
        m_until_eom = re.search(r"\b(?:sampai|hingga|until)\s+(?:akhir\s+bulan|end\s+of\s+(?:this\s+)?month)\b", low)
        if m_cnt or m_until_eom:
            # Normalize legacy shorthand to RFC-5545 only when appending COUNT/UNTIL
            base_rule = res.recurrence
            if not base_rule.upper().startswith("FREQ="):
                if base_rule == "daily":
                    base_rule = "FREQ=DAILY"
                elif base_rule == "weekdays":
                    base_rule = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
                elif base_rule == "weekend":
                    base_rule = "FREQ=WEEKLY;BYDAY=SA,SU"
                elif base_rule == "biweekly":
                    base_rule = "FREQ=WEEKLY;INTERVAL=2"
                elif base_rule.startswith("weekly:"):
                    code = _DAY_TO_RRULE.get(base_rule.split(":", 1)[1], "MO")
                    base_rule = f"FREQ=WEEKLY;BYDAY={code}"
                elif base_rule.startswith("monthly:"):
                    dom = base_rule.split(":", 1)[1]
                    base_rule = f"FREQ=MONTHLY;BYMONTHDAY={dom}"
                elif base_rule == "monthly":
                    base_rule = "FREQ=MONTHLY"
            if m_cnt:
                cnt_val = max(1, int(m_cnt.group(1)))
                base_rule = f"{base_rule};COUNT={cnt_val}"
            elif m_until_eom:
                last_dom = calendar.monthrange(now_local.year, now_local.month)[1]
                eom_utc = datetime(now_local.year, now_local.month, last_dom, 23, 59, 59, tzinfo=tz).astimezone(timezone.utc)
                base_rule = f"{base_rule};UNTIL={eom_utc.strftime('%Y%m%dT%H%M%SZ')}"
            res.recurrence = base_rule

    # 2. Relative offset ("in 30 minutes", "dalam 2 jam", "3 hari lagi", "two days from now")
    m_rel = re.search(
        r"\b(?:dalam|in)\s+(\d+|satu|dua|tiga|empat|lima|enam|one|two|three|four|five|six|a|an)\s+(menit|minutes?|mins?|jam|hours?|hrs?|hari|days?)\b",
        low,
    )
    if not m_rel:
        m_rel = re.search(
            r"\b(\d+|satu|dua|tiga|empat|lima|enam|one|two|three|four|five|six)\s+(menit|minutes?|jam|hours?|hari|days?)\s+(?:lagi|from\s+now)\b",
            low,
        )
    if m_rel:
        val = _parse_num_token(m_rel.group(1))
        unit = m_rel.group(2)
        if val is not None:
            if unit.startswith(("menit", "min")):
                target = now_local + timedelta(minutes=val)
                res.has_date = True
                res.has_time = True
            elif unit.startswith(("jam", "hour", "hr")):
                target = now_local + timedelta(hours=val)
                res.has_date = True
                res.has_time = True
            else:
                target = now_local + timedelta(days=val)
                res.has_date = True
            res.matched_spans.append(m_rel.group(0))
            if res.has_time:
                res.due_at_ms = int(target.astimezone(timezone.utc).timestamp() * 1000)
                res.reminder_at_ms = res.due_at_ms
                res.local_iso = target.isoformat()
                return res
            base_date = target.date()
        else:
            base_date = None
    else:
        base_date = None

    # 3. Pre-event reminder offsets (supports multiple, e.g., "H-1 dan 30 menit sebelumnya", "1 jam dan 15 menit sebelum")
    found_offsets: list[int] = []
    if re.search(r"\b(sejam\s+sebelum(?:nya)?|an?\s+hour\s+before)\b", low):
        found_offsets.append(60)
    if re.search(r"\bsetengah\s+jam\s+(?:sebelum(?:nya)?|before)\b", low):
        found_offsets.append(30)
    if re.search(r"\bseperempat\s+jam\s+(?:sebelum(?:nya)?|before)\b", low):
        found_offsets.append(15)
    for m_hday in re.finditer(r"\bh-(\d{1,2})\b", low):
        d_val = max(1, int(m_hday.group(1)))
        found_offsets.append(d_val * 24 * 60)
    for m_off in re.finditer(
        r"\b(\d{1,3})\s*(menit|mins?|minutes?|jam|hours?|hrs?|hari|days?)(?=\s+(?:sebelum(?:nya)?|before)|\s+(?:dan|and)\s+\d{1,3}\s*(?:menit|mins?|minutes?|jam|hours?|hrs?)\s+(?:sebelum(?:nya)?|before))",
        low,
    ):
        num_v = int(m_off.group(1))
        unit_v = m_off.group(2)
        if unit_v.startswith(("jam", "hour", "hr")):
            found_offsets.append(num_v * 60)
        elif unit_v.startswith(("hari", "day")):
            found_offsets.append(num_v * 24 * 60)
        else:
            found_offsets.append(num_v)
    if found_offsets:
        deduped_offsets: list[int] = []
        for off in found_offsets:
            if off > 0 and off not in deduped_offsets:
                deduped_offsets.append(off)
        res.reminder_offsets_min = deduped_offsets
        res.reminder_offset_min = deduped_offsets[0] if deduped_offsets else None

    # 4. Date resolution (absolute ISO, Indonesian/English month names, tgl DD, DD/MM, and relative dates)
    if base_date is None:
        _month_pat = "|".join(sorted(_MONTH_NAMES.keys(), key=len, reverse=True))
        m_iso = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", low)
        m_dmy_word = re.search(rf"\b(?:(?:tanggal|tgl\.?)\s+)?(\d{{1,2}})\s+({_month_pat})(?:\s+(20\d{{2}}))?\b", low)
        m_mdy_word = re.search(rf"\b({_month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d{{2}}))?\b", low)
        m_slash = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b", low)
        m_tgl_only = re.search(r"\b(?:tanggal|tgl\.?)\s+(\d{1,2})\b", low)

        if m_iso:
            try:
                base_date = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
                res.has_date = True
                res.matched_spans.append(m_iso.group(0))
            except ValueError:
                pass
        elif m_dmy_word:
            day_v = int(m_dmy_word.group(1))
            mon_v = _MONTH_NAMES[m_dmy_word.group(2)]
            yr_v = int(m_dmy_word.group(3)) if m_dmy_word.group(3) else now_local.year
            max_d = calendar.monthrange(yr_v, mon_v)[1]
            if 1 <= day_v <= max_d:
                cand_d = datetime(yr_v, mon_v, day_v).date()
                if not m_dmy_word.group(3) and cand_d < now_local.date():
                    yr_v += 1
                    max_d = calendar.monthrange(yr_v, mon_v)[1]
                    cand_d = datetime(yr_v, mon_v, min(day_v, max_d)).date()
                base_date = cand_d
                res.has_date = True
                res.matched_spans.append(m_dmy_word.group(0))
        elif m_mdy_word:
            mon_v = _MONTH_NAMES[m_mdy_word.group(1)]
            day_v = int(m_mdy_word.group(2))
            yr_v = int(m_mdy_word.group(3)) if m_mdy_word.group(3) else now_local.year
            max_d = calendar.monthrange(yr_v, mon_v)[1]
            if 1 <= day_v <= max_d:
                cand_d = datetime(yr_v, mon_v, day_v).date()
                if not m_mdy_word.group(3) and cand_d < now_local.date():
                    yr_v += 1
                    max_d = calendar.monthrange(yr_v, mon_v)[1]
                    cand_d = datetime(yr_v, mon_v, min(day_v, max_d)).date()
                base_date = cand_d
                res.has_date = True
                res.matched_spans.append(m_mdy_word.group(0))
        elif m_slash:
            d_v, m_v = int(m_slash.group(1)), int(m_slash.group(2))
            yr_v = int(m_slash.group(3)) if m_slash.group(3) else now_local.year
            if 1 <= m_v <= 12 and 1 <= d_v <= calendar.monthrange(yr_v, m_v)[1]:
                cand_d = datetime(yr_v, m_v, d_v).date()
                if not m_slash.group(3) and cand_d < now_local.date():
                    yr_v += 1
                    cand_d = datetime(yr_v, m_v, min(d_v, calendar.monthrange(yr_v, m_v)[1])).date()
                base_date = cand_d
                res.has_date = True
                res.matched_spans.append(m_slash.group(0))
        elif m_tgl_only and not re.search(r"\b(?:setiap|tiap|every)\s+(?:tanggal|tgl\.?)\s+\d{1,2}\b", low):
            dom_v = max(1, min(31, int(m_tgl_only.group(1))))
            yr_v, mon_v = now_local.year, now_local.month
            cand_d = datetime(yr_v, mon_v, min(dom_v, calendar.monthrange(yr_v, mon_v)[1])).date()
            if cand_d < now_local.date():
                yr_v, mon_v = (yr_v + 1, 1) if mon_v == 12 else (yr_v, mon_v + 1)
                cand_d = datetime(yr_v, mon_v, min(dom_v, calendar.monthrange(yr_v, mon_v)[1])).date()
            base_date = cand_d
            res.has_date = True
            res.matched_spans.append(m_tgl_only.group(0))
        elif re.search(r"\b(lusa|day\s+after\s+tomorrow)\b", low):
            base_date = (now_local + timedelta(days=2)).date()
            res.has_date = True
        elif re.search(r"\b(besok|tomorrow)\b", low):
            base_date = (now_local + timedelta(days=1)).date()
            res.has_date = True
        elif re.search(r"\b(hari\s+ini|today|malam\s+ini|tonight|nanti\s+(?:pagi|siang|sore|malam)|abis\s+magrib|abis\s+isya)\b", low):
            base_date = now_local.date()
            res.has_date = True
        elif re.search(r"\b(akhir\s+bulan|end\s+of\s+(?:this\s+)?month)\b", low):
            last_dom = calendar.monthrange(now_local.year, now_local.month)[1]
            base_date = now_local.date().replace(day=last_dom)
            res.has_date = True
        elif re.search(r"\b(awal\s+bulan\s+depan|beginning\s+of\s+next\s+month)\b", low):
            ny, nm = (now_local.year + 1, 1) if now_local.month == 12 else (now_local.year, now_local.month + 1)
            base_date = now_local.date().replace(year=ny, month=nm, day=1)
            res.has_date = True
        elif re.search(r"\b(this\s+weekend|akhir\s+pekan|weekend\s+ini)\b", low):
            base_date = _next_weekday(now_local, 5).date()  # Saturday
            res.has_date = True
        elif re.search(r"\b(minggu\s+depan|next\s+week)\b", low):
            # Check if a specific weekday is also mentioned ("next Monday")
            m_wd = re.search(
                r"\b(?:next\s+)?(senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
                low,
            )
            if m_wd and m_wd.group(1) != "minggu":
                base_date = _next_weekday(now_local, _DAY_NAMES[m_wd.group(1)], force_next_week=True).date()
            else:
                base_date = (now_local + timedelta(days=7)).date()
            res.has_date = True
        else:
            # Weekday mention ("Jumat sore", "Sabtu", "next Monday") — strip vocative "Friday" addressing the assistant!
            low_no_vocative = re.sub(r"^\s*(?:hey|hai|halo|hi|yo|ok|oke|tolong)?\s*,?\s*friday\b[,!:\s]*", "", low)
            low_no_vocative = re.sub(r",?\s*\bfriday\b\s*[.!?]*$", "", low_no_vocative)
            m_wd = re.search(
                r"\b(?:hari\s+|ke\s+|next\s+)?(senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
                low_no_vocative,
            )
            if m_wd:
                wd = _DAY_NAMES[m_wd.group(1)]
                base_date = _next_weekday(now_local, wd).date()
                res.has_date = True

    # 5. Clock time resolution
    hour: int | None = None
    minute: int = 0
    explicit_period: str | None = None

    if re.search(r"\b(pagi|morning|am)\b", low):
        explicit_period = "am"
    elif re.search(r"\b(siang|afternoon)\b", low):
        explicit_period = "afternoon"
    elif re.search(r"\b(sore|evening|after\s+work|pulang\s+kerja|abis\s+kerja)\b", low):
        explicit_period = "evening"
    elif re.search(r"\b(malam|tonight|night|pm)\b", low):
        explicit_period = "pm"

    # 5a. Indonesian "setengah X" idiom -> (X - 1):30! (e.g. "jam setengah delapan" = 7:30 or 19:30)
    m_half = re.search(
        r"\b(?:jam\s+|pukul\s+)?setengah\s+(\d{1,2}|satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas|dua\s+belas)\b",
        low,
    )
    if m_half:
        val = _parse_num_token(m_half.group(1))
        if val is not None and 1 <= val <= 12:
            hour = (val - 1) if val > 1 else 12
            minute = 30
            res.has_time = True
            res.matched_spans.append(m_half.group(0))

    # 5a2. Indonesian "jam X kurang Y" / "jam X lewat Y"
    if hour is None:
        m_kurang = re.search(
            r"\b(?:jam|pukul)\s+(\d{1,2})\s+kurang\s+(seperempat|setengah|\d{1,2})\s*(?:menit)?\s*(pagi|siang|sore|malam|am|pm)?\b",
            low,
        )
        m_lewat = re.search(
            r"\b(?:jam|pukul)\s+(\d{1,2})\s+(?:lewat|lebih)\s+(seperempat|setengah|\d{1,2})\s*(?:menit)?\s*(pagi|siang|sore|malam|am|pm)?\b",
            low,
        )
        if m_kurang:
            h_v = int(m_kurang.group(1))
            off_tok = m_kurang.group(2)
            off_m = 15 if off_tok == "seperempat" else (30 if off_tok == "setengah" else int(off_tok))
            if 0 <= h_v <= 23 and 1 <= off_m < 60:
                hour = (h_v - 1) % 24
                minute = 60 - off_m
                if m_kurang.group(3):
                    explicit_period = m_kurang.group(3)
                res.has_time = True
                res.matched_spans.append(m_kurang.group(0))
        elif m_lewat:
            h_v = int(m_lewat.group(1))
            off_tok = m_lewat.group(2)
            off_m = 15 if off_tok == "seperempat" else (30 if off_tok == "setengah" else int(off_tok))
            if 0 <= h_v <= 23 and 1 <= off_m < 60:
                hour = h_v
                minute = off_m
                if m_lewat.group(3):
                    explicit_period = m_lewat.group(3)
                res.has_time = True
                res.matched_spans.append(m_lewat.group(0))

    # 5b. Explicit clock ("jam 8 pagi", "jam 10:30", "at 9:00", "20.30", "jam 3 sore")
    if hour is None:
        m_clk = re.search(
            r"\b(?:jam|pukul|at|sekitar\s+jam)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|pagi|siang|sore|malam)?\b",
            low,
        )
        if not m_clk:
            m_clk = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", low)
        if not m_clk:
            m_clk = re.search(
                r"\b(?:jam|pukul)\s+(satu|dua|tiga|empat|lima|enam|tujuh|delapan|sembilan|sepuluh|sebelas|dua\s+belas)\s*(pagi|siang|sore|malam)?\b",
                low,
            )
        if m_clk:
            raw_h = _parse_num_token(m_clk.group(1))
            if raw_h is not None and 0 <= raw_h <= 23:
                hour = raw_h
                g2 = m_clk.group(2) if m_clk.lastindex and m_clk.lastindex >= 2 else None
                g3 = m_clk.group(3) if m_clk.lastindex and m_clk.lastindex >= 3 else None
                if g2 and g2.isdigit():
                    minute = min(59, int(g2))
                elif g2 and not g2.isdigit():
                    explicit_period = g2
                if g3:
                    explicit_period = g3
                res.has_time = True
                res.matched_spans.append(m_clk.group(0))

    # 5c. Named prayer / cultural / noon / midnight anchors
    if hour is None:
        if re.search(r"\b(abis|habis|setelah)\s+magh?rib\b", low):
            hour, minute, res.has_time = 18, 30, True
        elif re.search(r"\b(abis|habis|setelah)\s+isya\b", low):
            hour, minute, res.has_time = 19, 30, True
        elif re.search(r"\b(abis|habis|setelah)\s+subuh\b", low):
            hour, minute, res.has_time = 5, 30, True
        elif re.search(r"\bsubuh\b", low):
            hour, minute, res.has_time = 5, 0, True
        elif re.search(r"\b(tengah\s+malam|midnight)\b", low):
            hour, minute, res.has_time = 0, 0, True
        elif re.search(r"\b(tengah\s+hari|noon)\b", low):
            hour, minute, res.has_time = 12, 0, True
        elif re.search(r"\b(after\s+work|pas\s+pulang\s+kerja|abis\s+kerja|pulang\s+kerja)\b", low) and allow_period_defaults:
            hour, minute, res.has_time = 18, 0, True

    # Adjust AM/PM for 12-hour clock expressions
    if hour is not None:
        if explicit_period in ("pm", "malam") and 1 <= hour <= 11:
            hour += 12
        elif explicit_period in ("evening", "sore") and 1 <= hour <= 11:
            hour += 12
        elif explicit_period in ("afternoon", "siang") and 1 <= hour <= 5:
            hour += 12
        elif explicit_period in ("am", "pagi") and hour == 12:
            hour = 0
        elif explicit_period is None and 1 <= hour <= 11:
            # If today and AM time already passed, prefer PM if still in the future today;
            # otherwise if it's tomorrow with an ambiguous small hour and no period, mark ambiguity or assume daytime
            if base_date == now_local.date() or base_date is None:
                cand_am = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
                cand_pm = now_local.replace(hour=hour + 12, minute=minute, second=0, microsecond=0)
                if cand_am <= now_local < cand_pm:
                    hour += 12
                    base_date = now_local.date()
                    res.has_date = True
    elif res.has_date and allow_period_defaults:
        # Soft period defaults ONLY when user explicitly said morning/afternoon/evening/tonight
        if re.search(r"\b(besok\s+pagi|tomorrow\s+morning|nanti\s+pagi)\b", low):
            hour, minute, res.has_time = 8, 0, True
        elif re.search(r"\b(nanti\s+siang|tomorrow\s+afternoon)\b", low):
            hour, minute, res.has_time = 13, 0, True
        elif re.search(r"\b(sore|tomorrow\s+evening|jum'?at\s+sore)\b", low):
            hour, minute, res.has_time = 16, 30, True
        elif re.search(r"\b(nanti\s+malam|malam\s+ini|tonight)\b", low):
            hour, minute, res.has_time = 20, 0, True

    if base_date is None and hour is not None:
        cand = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        base_date = (now_local + timedelta(days=1)).date() if cand <= now_local else now_local.date()
        res.has_date = True

    if base_date is not None:
        if hour is not None:
            dt_local = datetime(base_date.year, base_date.month, base_date.day, hour, minute, tzinfo=tz)
            res.due_at_ms = int(dt_local.astimezone(timezone.utc).timestamp() * 1000)
            res.local_iso = dt_local.isoformat()
            if res.reminder_offset_min:
                rem_dt = dt_local - timedelta(minutes=res.reminder_offset_min)
                res.reminder_at_ms = int(rem_dt.astimezone(timezone.utc).timestamp() * 1000)
            else:
                res.reminder_at_ms = res.due_at_ms
        else:
            # Date-only task (no clock time invented!) -> store noon UTC date anchor, mark has_time=False
            dt_local = datetime(base_date.year, base_date.month, base_date.day, 23, 59, tzinfo=tz)
            res.due_at_ms = int(dt_local.astimezone(timezone.utc).timestamp() * 1000)
            res.local_iso = base_date.isoformat()
            res.ambiguity = "missing_time"

    return res


# ── Phase 1 & 3: Natural-Language Intent & Structured Task Extraction ─────────

def _infer_category(text: str) -> str:
    for cat, pat in _CATEGORY_KEYWORDS:
        if pat.search(text):
            return cat
    return "general"


def _infer_priority(text: str) -> int:
    if re.search(r"\b(urgent|penting\s+banget|asap|high\s+priority|prioritas\s+tinggi|segera|harus\s+banget)\b", text, re.I):
        return 3
    if re.search(r"\b(santai|low\s+priority|kapan-kapan|gak\s+buru-buru)\b", text, re.I):
        return 1
    return 2


def _clean_task_title(raw_text: str) -> str:
    """Strip conversational scaffolding & temporal clauses to extract a crisp, natural task title."""
    t = raw_text.strip()
    # Remove assistant address
    t = re.sub(r"^(?:(?:hey|hei|hi|hai|ok|okay)\s+)?friday[,:\s]+", "", t, flags=re.I)
    # Remove leading temporal / conversational prefixes
    t = re.sub(
        r"^(?:tolong\s+|please\s+|coba\s+)?(?:besok\s+(?:pagi|siang|sore|malam)?|nanti\s+(?:pagi|siang|sore|malam)|"
        r"malam\s+ini|lusa|minggu\s+depan|jum'?at\s+sore|sabtu|senin|selasa|rabu|kamis|tadi\s+gw\s+bilang\s+mau|"
        r"kayaknya\s+jum'?at|abis\s+kerja|abis\s+magh?rib)[,\s]+",
        "",
        t,
        flags=re.I,
    )
    # Remove explicit command wrappers
    t = re.sub(
        r"\b(?:jangan\s+(?:sampai\s+)?lupa\s+)?(?:tolong\s+)?(?:ingetin|ingatkan|remind)\s+(?:gw|gua|aku|saya|me)\s+(?:buat|untuk|to|kalau)?\s*",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"\b(?:gw|gua|aku|saya|i)\s+(?:ada|harus|perlu|mau|still\s+need\s+to|need\s+to|have\s+to)\s+",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"[,.\s]*(?:masukin\s+(?:ke\s+)?(?:todo|task\s+list)|add\s+(?:this\s+)?to\s+(?:my\s+)?(?:todo|tasks?)|"
        r"catetin\s*(?:dulu|ya)?|catet\s*(?:ya)?|dong|ya|please)[.!?]*$",
        "",
        t,
        flags=re.I,
    )
    # Remove trailing clock/date/offset fragments cleanly
    t = re.sub(
        r"[,.\s]*(?:terus\s+)?(?:ingetin\s+(?:gw\s+)?)?(?:sejam\s+sebelum(?:nya)?|\d+\s+menit\s+sebelum(?:nya)?|"
        r"jam\s+(?:setengah\s+)?[\w:.]+(?:\s+(?:pagi|siang|sore|malam))?|tomorrow\s+(?:morning|afternoon|evening)?|"
        r"after\s+work|minggu\s+depan|besok(?:\s+pagi)?|nanti\s+malam)[.!?]*$",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(r"^(?:buat|untuk|to|ada|yang)\s+", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.-!?")
    if t:
        t = t[0].upper() + t[1:]
    return t


def parse_natural_task_input(
    raw_text: str,
    *,
    now: datetime | None = None,
    tz: Any = DEFAULT_TZ,
) -> ParsedTaskIntent:
    """Classify natural conversational input into a structured task/reminder intent."""
    text = (raw_text or "").strip()
    if not text:
        return ParsedTaskIntent(intent="NONE", raw_text=text)

    # Guard: never mutate from hypotheticals, past anecdotes, or explicit negative instructions
    if _HYPOTHETICAL_RE.search(text) or _PAST_ONLY_RE.search(text):
        return ParsedTaskIntent(intent="NONE", raw_text=text, confidence=0.1)
    if re.search(
        r"\b(jangan\s+(?:hapus|delete|buang|bikin|buat|catet|catat|simpan|ubah|pindahin|reschedule|archive|gabungin)|"
        r"gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|tak\s+perlu|"
        r"don'?t\s+(?:delete|remove|create|add|save|change|reschedule|archive|merge)|"
        r"never\s*mind|gak\s+jadi|ga\s+jadi|nggak\s+jadi)\b",
        text,
        re.I,
    ):
        return ParsedTaskIntent(intent="NONE", raw_text=text, confidence=0.1)

    temporal = resolve_temporal_expression(text, now=now, tz=tz)
    wants_rem = bool(_REMINDER_CUE_RE.search(text))
    has_todo_cue = bool(_TODO_CUE_RE.search(text))
    has_obligation = bool(_OBLIGATION_CUE_RE.search(text))
    refers_prev = bool(_FOLLOWUP_REF_RE.search(text))

    # 1. Read / Query intents
    if _LIST_OVERDUE_RE.search(text):
        return ParsedTaskIntent(intent="LIST_OVERDUE", temporal=temporal, confidence=0.92, raw_text=text)
    if _LIST_UPCOMING_RE.search(text):
        return ParsedTaskIntent(intent="LIST_UPCOMING", temporal=temporal, confidence=0.92, raw_text=text)

    # 2. Mutation intents on existing tasks (Complete / Delete / Reschedule / Priority)
    if _COMPLETE_RE.search(text):
        ref_q = re.sub(_COMPLETE_RE, "", text)
        ref_q = re.sub(r"\b(yang|task|todo|reminder|tadi|itu|udah|sudah)\b", "", ref_q, flags=re.I).strip(" ,.!?")
        return ParsedTaskIntent(
            intent="COMPLETE_TODO",
            reference_query=ref_q,
            refers_to_previous=refers_prev or not ref_q,
            confidence=0.92,
            raw_text=text,
        )

    if _DELETE_RE.search(text) and (refers_prev or re.search(r"\b(task|todo|reminder)\b", text, re.I)):
        ref_q = re.sub(r"\b(hapus|delete|remove|batalin|cancel|buang|task|todo|reminder|yang|tadi|itu)\b", "", text, flags=re.I).strip(" ,.!?")
        return ParsedTaskIntent(
            intent="DELETE_TODO",
            reference_query=ref_q,
            refers_to_previous=refers_prev or not ref_q,
            confidence=0.88,
            raw_text=text,
        )

    if _RESCHEDULE_RE.search(text):
        ref_q = re.sub(
            r"\b(pindahin|pindahkan|geser|undur|tunda|postpone|reschedule|move|reminder|task|todo|yang|tadi|itu|ke|sampai|aja|jangan|besok|sabtu|minggu|senin|selasa|rabu|kamis|jum'?at|depan|friday|saturday|monday)\b",
            "",
            text,
            flags=re.I,
        ).strip(" ,.!?")
        return ParsedTaskIntent(
            intent="RESCHEDULE_TASK",
            reference_query=ref_q,
            refers_to_previous=refers_prev or not ref_q,
            temporal=temporal,
            confidence=0.9,
            raw_text=text,
        )

    if _PRIORITY_RE.search(text):
        return ParsedTaskIntent(
            intent="SET_PRIORITY",
            priority=3,
            refers_to_previous=True,
            confidence=0.88,
            raw_text=text,
        )

    # 3. Creation intents (Reminder / Todo / Task + Reminder)
    if wants_rem or has_todo_cue or (has_obligation and (temporal.has_date or temporal.has_time or len(text.split()) >= 4)):
        title = _clean_task_title(text)
        category = _infer_category(text)
        priority = _infer_priority(text)

        if wants_rem and (has_todo_cue or has_obligation or temporal.reminder_offset_min):
            intent = "CREATE_TASK_WITH_REMINDER"
        elif wants_rem:
            intent = "CREATE_REMINDER"
        else:
            intent = "CREATE_TODO"

        # Temporal ambiguity rule: if user explicitly asked for a reminder on a date with NO time ("Besok ingetin gw"),
        # ask one crisp clarification instead of silently inventing an hour!
        needs_clarify = False
        clarify_q = None
        if wants_rem and temporal.has_date and not temporal.has_time and not title:
            needs_clarify = True
            clarify_q = "Mau diingetin tentang apa dan jam berapa?"
        elif wants_rem and temporal.has_date and not temporal.has_time:
            needs_clarify = True
            clarify_q = f"Siap, untuk \"{title}\" mau diingetin jam berapa?"
        elif not title:
            needs_clarify = True
            clarify_q = "Boleh sebutin nama task atau reminder-nya?"

        return ParsedTaskIntent(
            intent=intent,
            title=title,
            category=category,
            priority=priority,
            temporal=temporal,
            wants_reminder=wants_rem,
            confidence=0.92 if (wants_rem or has_todo_cue) else 0.78,
            needs_clarification=needs_clarify,
            clarification_question=clarify_q,
            raw_text=text,
        )

    return ParsedTaskIntent(intent="NONE", raw_text=text, confidence=0.15)


# ── Phase 4, 5 & 10: Canonical Task Intelligence Service ──────────────────────

_THREAD_LAST_TASK: dict[str, str] = {}


def _extract_reminder_at_ms(task: dict[str, Any]) -> int | None:
    if task.get("reminderAt") is not None:
        try:
            return int(task["reminderAt"])
        except (TypeError, ValueError):
            pass
    notes = str(task.get("notes") or "")
    m = re.search(r"\[reminder_at:(\d+)\]", notes)
    if m:
        return int(m.group(1))
    return int(task["dueAt"]) if task.get("dueAt") else None


def _extract_recurrence(task: dict[str, Any]) -> str | None:
    notes = str(task.get("notes") or "")
    m = re.search(r"\[recurrence:([^\]]+)\]", notes)
    return m.group(1).strip() if m else None


def _compute_next_occurrence_ms(base_ms: int, recurrence: str, tz: Any = DEFAULT_TZ) -> int:
    dt = datetime.fromtimestamp(base_ms / 1000, tz=timezone.utc).astimezone(tz)
    if recurrence == "daily":
        nxt = dt + timedelta(days=1)
    elif recurrence == "weekdays":
        nxt = dt + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
    elif recurrence == "weekend":
        nxt = dt + timedelta(days=1)
        while nxt.weekday() < 5:
            nxt += timedelta(days=1)
    elif recurrence == "biweekly":
        nxt = dt + timedelta(days=14)
    elif recurrence.startswith("weekly"):
        nxt = dt + timedelta(days=7)
    elif recurrence.startswith("monthly"):
        ny, nm = (dt.year + 1, 1) if dt.month == 12 else (dt.year, dt.month + 1)
        last_dom = calendar.monthrange(ny, nm)[1]
        nxt = dt.replace(year=ny, month=nm, day=min(dt.day, last_dom))
    else:
        nxt = dt + timedelta(days=7)
    return int(nxt.astimezone(timezone.utc).timestamp() * 1000)


def _format_local_due(ms: int | None, tz: Any = DEFAULT_TZ) -> str:
    if not ms:
        return "tanpa jadwal"
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(tz)
    return dt.strftime("%a, %d %b %H:%M WIB")


def _build_notes_meta(
    base_notes: str | None,
    *,
    reminder_at_ms: int | None = None,
    recurrence: str | None = None,
    category: str | None = None,
    surface: str | None = None,
) -> str | None:
    clean = re.sub(r"\s*\[(?:reminder_at|recurrence|category|surface):[^\]]+\]", "", str(base_notes or "")).strip()
    meta: list[str] = []
    if reminder_at_ms:
        meta.append(f"[reminder_at:{int(reminder_at_ms)}]")
    if recurrence:
        meta.append(f"[recurrence:{recurrence}]")
    if category and category != "general":
        meta.append(f"[category:{category}]")
    if surface:
        meta.append(f"[surface:{surface}]")
    joined = " ".join([p for p in [clean, *meta] if p]).strip()
    return joined or None


class TaskIntelligenceService:
    """Canonical natural-language & lifecycle task manager backed by PocketDockRepository."""

    def __init__(self, repository: Any, *, tz: Any = DEFAULT_TZ) -> None:
        self.repository = repository
        self.tz = tz

    def _find_matching_tasks(
        self,
        existing: list[dict[str, Any]],
        query: str,
        *,
        thread_id: str | None = None,
        prefer_open: bool = True,
    ) -> list[dict[str, Any]]:
        pool = [t for t in existing if not prefer_open or str(t.get("statusName") or "").upper() != "DONE"]
        if not pool:
            pool = list(existing)

        q = (query or "").strip().lower()
        if q:
            exact = [t for t in pool if q in str(t.get("title") or "").lower()]
            if exact:
                return exact
            tokens = [w for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 3]
            if tokens:
                scored = [
                    (sum(1 for tok in tokens if tok in str(t.get("title") or "").lower()), t)
                    for t in pool
                ]
                best = [t for score, t in sorted(scored, key=lambda x: -x[0]) if score > 0]
                if best:
                    return best

        if thread_id and thread_id in _THREAD_LAST_TASK:
            tid = _THREAD_LAST_TASK[thread_id]
            hit = [t for t in pool if str(t.get("id") or "") == tid]
            if hit:
                return hit

        # Fallback to most recently updated open task when user says "yang tadi"
        if pool:
            latest = sorted(pool, key=lambda t: int(t.get("updatedAt") or t.get("createdAt") or 0), reverse=True)
            return [latest[0]]
        return []

    async def execute_natural_language(
        self,
        raw_text: str,
        *,
        thread_id: str | None = None,
        client_surface: str = "aoi_web",
        now: datetime | None = None,
        allow_delete: bool = False,
        message_timestamp: Any = None,
        source_message_id: str | None = None,
    ) -> dict[str, Any]:
        # Anchor relative date resolution to originating message_timestamp when provided (never retrieval time!)
        anchor_now = now
        if message_timestamp is not None:
            from temporal_context import parse_timestamp

            parsed_msg_dt = parse_timestamp(message_timestamp)
            if parsed_msg_dt is not None:
                anchor_now = parsed_msg_dt.astimezone(self.tz)
        parsed = parse_natural_task_input(raw_text, now=anchor_now, tz=self.tz)
        if parsed.intent == "NONE":
            return {"ok": False, "intent": "NONE", "handled": False, "message": "Not a task or reminder command."}

        if parsed.needs_clarification:
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "needs_clarification": True,
                "clarification_question": parsed.clarification_question,
                "draft": {
                    "title": parsed.title,
                    "category": parsed.category,
                    "due_at": parsed.temporal.local_iso,
                },
            }

        now_dt = (now or datetime.now(self.tz)).astimezone(self.tz)
        now_ms = int(now_dt.astimezone(timezone.utc).timestamp() * 1000)
        listed = await self.repository.list_tasks()
        existing: list[dict[str, Any]] = listed.get("tasks", [])

        # ── READ: Overdue / Upcoming / Summary ────────────────────────────────
        if parsed.intent in ("LIST_OVERDUE", "LIST_UPCOMING"):
            open_tasks = [t for t in existing if str(t.get("statusName") or "").upper() != "DONE"]
            overdue = [t for t in open_tasks if t.get("dueAt") and int(t["dueAt"]) < now_ms]
            upcoming = sorted(
                [t for t in open_tasks if not t.get("dueAt") or int(t["dueAt"]) >= now_ms],
                key=lambda t: (int(t.get("dueAt") or 9_999_999_999_999), -int(t.get("priorityWeight") or 2)),
            )
            if parsed.intent == "LIST_OVERDUE":
                summary = (
                    f"Ada {len(overdue)} task yang lewat deadline: "
                    + ", ".join(str(t.get("title")) for t in overdue[:5])
                    if overdue
                    else "Mantap, belum ada task yang overdue."
                )
                return {"ok": True, "intent": parsed.intent, "handled": True, "tasks": overdue, "summary": summary}

            lines = []
            if overdue:
                lines.append(f"Overdue ({len(overdue)}): " + ", ".join(str(t.get("title")) for t in overdue[:3]))
            if upcoming:
                lines.append(
                    f"Upcoming ({len(upcoming)}): "
                    + ", ".join(f"{t.get('title')} ({_format_local_due(t.get('dueAt'), self.tz)})" for t in upcoming[:5])
                )
            summary = " | ".join(lines) if lines else "Belum ada task aktif saat ini."
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "overdue": overdue,
                "tasks": upcoming,
                "summary": summary,
            }

        # ── CREATE (with Idempotent Duplicate Prevention!) ───────────────────
        if parsed.intent in ("CREATE_TODO", "CREATE_REMINDER", "CREATE_TASK_WITH_REMINDER"):
            norm_title = re.sub(r"\s+", " ", parsed.title.lower()).strip()
            for t in existing:
                if str(t.get("statusName") or "").upper() == "DONE":
                    continue
                if re.sub(r"\s+", " ", str(t.get("title") or "").lower()).strip() == norm_title:
                    # Idempotent match -> update schedule if new time given, otherwise return existing without duplicating!
                    if thread_id:
                        _THREAD_LAST_TASK[thread_id] = str(t["id"])
                    if parsed.temporal.due_at_ms and parsed.temporal.due_at_ms != t.get("dueAt"):
                        updated = {
                            **t,
                            "dueAt": parsed.temporal.due_at_ms,
                            "notes": _build_notes_meta(
                                t.get("notes"),
                                reminder_at_ms=parsed.temporal.reminder_at_ms if parsed.wants_reminder else None,
                                recurrence=parsed.temporal.recurrence,
                                category=parsed.category,
                                surface=client_surface,
                            ),
                            "updatedAt": now_ms,
                        }
                        res = await self.repository.push_tasks([updated])
                        return {
                            "ok": True,
                            "intent": parsed.intent,
                            "handled": True,
                            "deduplicated": True,
                            "task": updated,
                            "summary": f"Task \"{updated['title']}\" udah ada — jadwalnya diperbarui ke {_format_local_due(updated['dueAt'], self.tz)}.",
                            **res,
                        }
                    return {
                        "ok": True,
                        "intent": parsed.intent,
                        "handled": True,
                        "deduplicated": True,
                        "task": t,
                        "summary": f"Task \"{t['title']}\" sudah ada di list kamu.",
                    }

            tags = ["friday", client_surface]
            if parsed.category != "general":
                tags.append(parsed.category)
            if parsed.wants_reminder:
                tags.append("reminder")

            meta_notes = _build_notes_meta(
                None,
                reminder_at_ms=parsed.temporal.reminder_at_ms if parsed.wants_reminder else None,
                recurrence=parsed.temporal.recurrence,
                category=parsed.category,
                surface=client_surface,
            )
            if source_message_id:
                meta_notes = f"{meta_notes or ''} [source_msg:{source_message_id}]".strip()
            new_task = {
                "id": str(uuid.uuid4()),
                "title": parsed.title,
                "notes": meta_notes,
                "statusName": "TODO",
                "priorityWeight": parsed.priority,
                "dueAt": parsed.temporal.due_at_ms,
                "serializedTags": json.dumps(tags),
                "sourcePocketItemId": None,
                "createdAt": now_ms,
                "updatedAt": now_ms,
                "completedAt": None,
            }
            res = await self.repository.push_tasks([new_task])
            if thread_id:
                _THREAD_LAST_TASK[thread_id] = new_task["id"]
            when_str = f" ({_format_local_due(new_task['dueAt'], self.tz)})" if new_task["dueAt"] else ""
            rem_str = (
                f", reminder diset {_format_local_due(parsed.temporal.reminder_at_ms, self.tz)}"
                if parsed.wants_reminder and parsed.temporal.reminder_at_ms
                else ""
            )
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "deduplicated": False,
                "task": new_task,
                "summary": f"Sip, \"{new_task['title']}\" udah masuk ke PocketDock{when_str}{rem_str}.",
                **res,
            }

        # ── COMPLETE (with Recurring Task Auto-Next!) ─────────────────────────
        if parsed.intent == "COMPLETE_TODO":
            matches = self._find_matching_tasks(existing, parsed.reference_query, thread_id=thread_id)
            if not matches:
                return {"ok": False, "intent": parsed.intent, "handled": True, "error": "Task yang dimaksud belum ketemu."}
            if len(matches) > 1 and parsed.reference_query:
                return {
                    "ok": True,
                    "intent": parsed.intent,
                    "handled": True,
                    "needs_clarification": True,
                    "clarification_question": "Ada beberapa task yang mirip: "
                    + ", ".join(f"\"{m['title']}\"" for m in matches[:4])
                    + ". Yang mana yang selesai?",
                }
            target = matches[0]
            updated = {**target, "statusName": "DONE", "updatedAt": now_ms, "completedAt": now_ms}
            to_push = [updated]
            recurrence = _extract_recurrence(target)
            next_occ = None
            if recurrence and target.get("dueAt"):
                next_due = _compute_next_occurrence_ms(int(target["dueAt"]), recurrence, self.tz)
                next_occ = {
                    **target,
                    "id": str(uuid.uuid4()),
                    "statusName": "TODO",
                    "dueAt": next_due,
                    "notes": _build_notes_meta(
                        target.get("notes"),
                        reminder_at_ms=next_due,
                        recurrence=recurrence,
                    ),
                    "createdAt": now_ms,
                    "updatedAt": now_ms,
                    "completedAt": None,
                }
                to_push.append(next_occ)
            res = await self.repository.push_tasks(to_push)
            extra = f" Jadwal berikutnya dibuat untuk {_format_local_due(next_occ['dueAt'], self.tz)}." if next_occ else ""
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "task": updated,
                "next_occurrence": next_occ,
                "summary": f"Mantap, \"{target['title']}\" ditandai selesai.{extra}",
                **res,
            }

        # ── RESCHEDULE / POSTPONE ─────────────────────────────────────────────
        if parsed.intent == "RESCHEDULE_TASK":
            matches = self._find_matching_tasks(existing, parsed.reference_query, thread_id=thread_id)
            if not matches:
                return {"ok": False, "intent": parsed.intent, "handled": True, "error": "Task yang mau dipindahin belum ketemu."}
            if not parsed.temporal.due_at_ms:
                return {
                    "ok": True,
                    "intent": parsed.intent,
                    "handled": True,
                    "needs_clarification": True,
                    "clarification_question": f"Mau pindahin \"{matches[0]['title']}\" ke hari/jam berapa?",
                }
            target = matches[0]
            updated = {
                **target,
                "dueAt": parsed.temporal.due_at_ms,
                "notes": _build_notes_meta(
                    target.get("notes"),
                    reminder_at_ms=parsed.temporal.reminder_at_ms or parsed.temporal.due_at_ms,
                    recurrence=_extract_recurrence(target),
                ),
                "updatedAt": now_ms,
            }
            res = await self.repository.push_tasks([updated])
            if thread_id:
                _THREAD_LAST_TASK[thread_id] = str(updated["id"])
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "task": updated,
                "summary": f"Sip, \"{target['title']}\" dipindahin ke {_format_local_due(updated['dueAt'], self.tz)}.",
                **res,
            }

        # ── SET PRIORITY ──────────────────────────────────────────────────────
        if parsed.intent == "SET_PRIORITY":
            matches = self._find_matching_tasks(existing, parsed.reference_query, thread_id=thread_id)
            if not matches:
                return {"ok": False, "intent": parsed.intent, "handled": True, "error": "Task belum ketemu."}
            target = matches[0]
            updated = {**target, "priorityWeight": parsed.priority, "updatedAt": now_ms}
            res = await self.repository.push_tasks([updated])
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "task": updated,
                "summary": f"Prioritas \"{target['title']}\" dinaikkan ke High.",
                **res,
            }

        # ── DELETE (always requires explicit confirmation before soft-deleting!) ──
        if parsed.intent == "DELETE_TODO":
            matches = self._find_matching_tasks(existing, parsed.reference_query, thread_id=thread_id)
            if not matches:
                return {"ok": False, "intent": parsed.intent, "handled": True, "error": "Task yang mau dihapus belum ketemu."}
            target = matches[0]
            if not allow_delete:
                return {
                    "ok": True,
                    "intent": parsed.intent,
                    "handled": True,
                    "requires_confirmation": True,
                    "risk": "high",
                    "entity": "task",
                    "action": "delete",
                    "entity_id": str(target.get("id") or ""),
                    "target_title": str(target.get("title") or ""),
                    "summary": f"Konfirmasi diperlukan sebelum menghapus task \"{target['title']}\". Lanjut?",
                }
            updated = {**target, "statusName": "DONE", "notes": f"{target.get('notes') or ''} [deleted]".strip(), "updatedAt": now_ms, "completedAt": now_ms}
            res = await self.repository.push_tasks([updated])
            return {
                "ok": True,
                "intent": parsed.intent,
                "handled": True,
                "task": updated,
                "summary": f"Task \"{target['title']}\" sudah dihapus dari daftar aktif.",
                **res,
            }

        return {"ok": False, "intent": parsed.intent, "handled": False}

    async def snooze_task(self, task_id: str, minutes: int = 15) -> dict[str, Any]:
        listed = await self.repository.list_tasks()
        target = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == task_id), None)
        if not target:
            return {"ok": False, "error": f"Task '{task_id}' not found"}
        now_ms = int(time.time() * 1000)
        new_rem_ms = now_ms + max(1, min(1440, int(minutes))) * 60_000
        updated = {
            **target,
            "dueAt": max(int(target.get("dueAt") or 0), new_rem_ms),
            "notes": _build_notes_meta(
                target.get("notes"),
                reminder_at_ms=new_rem_ms,
                recurrence=_extract_recurrence(target),
            ),
            "updatedAt": now_ms,
        }
        res = await self.repository.push_tasks([updated])
        return {"ok": True, "task": updated, "snoozed_until": _format_local_due(new_rem_ms, self.tz), **res}

    async def get_due_reminders(self, *, window_minutes: int = 10, now: datetime | None = None) -> dict[str, Any]:
        """Return open tasks whose reminder_at (or due_at) is due within window_minutes (or overdue up to 24h)."""
        now_dt = (now or datetime.now(self.tz)).astimezone(self.tz)
        now_ms = int(now_dt.astimezone(timezone.utc).timestamp() * 1000)
        horizon_ms = now_ms + window_minutes * 60_000
        floor_ms = now_ms - 24 * 60 * 60_000

        listed = await self.repository.list_tasks()
        due_items: list[dict[str, Any]] = []
        for t in listed.get("tasks", []):
            if str(t.get("statusName") or "").upper() == "DONE":
                continue
            rem_ms = _extract_reminder_at_ms(t)
            if rem_ms and floor_ms <= rem_ms <= horizon_ms:
                due_items.append(
                    {
                        "id": str(t.get("id") or ""),
                        "title": str(t.get("title") or "Task"),
                        "due_at_ms": t.get("dueAt"),
                        "reminder_at_ms": rem_ms,
                        "overdue": rem_ms < now_ms,
                        "priority": int(t.get("priorityWeight") or 2),
                        "local_time": _format_local_due(rem_ms, self.tz),
                        "dedup_key": f"rem-{t.get('id')}-{rem_ms // 60_000}",
                    }
                )
        due_items.sort(key=lambda x: (not x["overdue"], -x["priority"], x["reminder_at_ms"]))
        return {"ok": True, "source": listed.get("source"), "now_ms": now_ms, "reminders": due_items}
