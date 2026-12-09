"""AOI Date-Exact, Week-Aware UNDIRA Campus Intelligence Engine.

Eliminates schedule/day confusion and stale Google Meet links by:
1. Resolving exact target date(s) in WIB from natural Indonesian/English queries
   ("hari ini", "besok", "lusa", "senin..minggu", "sabtu depan", "30 nov", "minggu ini").
2. Enforcing Sunday ("Minggu") = NO CLASSES, automatically pivoting to pending Kulon
   assignments, quizzes, and forums plus a clearly separated Monday preview.
3. Parsing Moodle weekly section date ranges (e.g. "21 November - 27 November",
   "27 November - 3 December") against the exact target date:
   - Inside range  -> verified_current (safe active GMeet link)
   - Past range    -> stale_only (NEVER exposes expired link as active; computes expected
                      next Pertemuan and reminds Bleu to check GC / WhatsApp)
   - Empty         -> missing (explicitly tells Bleu module/GMeet not posted yet)
4. Preserving compact, pre-verified briefings so Friday's prompt never truncates
   a 190 KB campus_cache.json blob.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

WIB = timezone(timedelta(hours=7))

WEEKDAY_ID = (
    "Senin",
    "Selasa",
    "Rabu",
    "Kamis",
    "Jumat",
    "Sabtu",
    "Minggu",
)

_DAY_NAME_TO_IDX: dict[str, int] = {
    "senin": 0,
    "monday": 0,
    "mon": 0,
    "mo": 0,
    "selasa": 1,
    "tuesday": 1,
    "tue": 1,
    "tu": 1,
    "rabu": 2,
    "wednesday": 2,
    "wed": 2,
    "we": 2,
    "kamis": 3,
    "thursday": 3,
    "thu": 3,
    "th": 3,
    "jumat": 4,
    "jum'at": 4,
    "jumaat": 4,
    "friday": 4,
    "fri": 4,
    "fr": 4,
    "sabtu": 5,
    "saturday": 5,
    "sat": 5,
    "sa": 5,
    "minggu": 6,
    "ahad": 6,
    "sunday": 6,
    "sun": 6,
    "su": 6,
}

_MONTH_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "januari": 1,
    "feb": 2,
    "february": 2,
    "februari": 2,
    "mar": 3,
    "march": 3,
    "maret": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mei": 5,
    "jun": 6,
    "june": 6,
    "juni": 6,
    "jul": 7,
    "july": 7,
    "juli": 7,
    "aug": 8,
    "august": 8,
    "agu": 8,
    "agustus": 8,
    "agt": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "okt": 10,
    "oktober": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "des": 12,
    "desember": 12,
}

_SECTION_RANGE_RE = re.compile(
    r"(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?\s*[-–—]\s*(\d{1,2})\s+([A-Za-z]+)(?:\s+(\d{4}))?",
    re.IGNORECASE,
)

_MEETING_NUM_RE = re.compile(
    r"(?:pertemuan|pert\.?|meeting|week|minggu|vm|p)\s*[-:#]?\s*(\d{1,2})\b",
    re.IGNORECASE,
)

_EXPLICIT_ISO_RE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
_EXPLICIT_DMY_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b")
_EXPLICIT_DAY_MON_RE = re.compile(
    r"\b(\d{1,2})\s+(jan(?:uari|uary)?|feb(?:ruari|ruary)?|mar(?:et|ch)?|apr(?:il)?|mei|may|"
    r"jun(?:i|e)?|jul(?:i|y)?|agu(?:stus)?|agt|aug(?:ust)?|sep(?:t|tember)?|"
    r"okt(?:ober)?|oct(?:ober)?|nov(?:ember)?|des(?:ember)?|dec(?:ember)?)(?:\s+(20\d{2}))?\b",
    re.IGNORECASE,
)


def _now_wib(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(WIB)
    if now.tzinfo is None:
        return now.replace(tzinfo=WIB)
    return now.astimezone(WIB)


def format_date_id(d: date) -> str:
    months_id = (
        "",
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "Mei",
        "Jun",
        "Jul",
        "Agu",
        "Sep",
        "Okt",
        "Nov",
        "Des",
    )
    return f"{WEEKDAY_ID[d.weekday()]}, {d.day} {months_id[d.month]} {d.year}"


def normalize_day_idx(raw_day: str | None) -> int | None:
    if not raw_day:
        return None
    cleaned = re.sub(r"[^a-z']", "", raw_day.strip().lower())
    return _DAY_NAME_TO_IDX.get(cleaned)


def extract_meeting_number(text: str | None) -> int | None:
    if not text:
        return None
    m = _MEETING_NUM_RE.search(text)
    if not m:
        return None
    try:
        num = int(m.group(1))
        return num if 1 <= num <= 20 else None
    except ValueError:
        return None


def parse_moodle_section_range(
    section: str | None,
    ref_date: date,
) -> tuple[date, date] | None:
    """Parse Moodle weekly section string like '21 November - 27 November' or '28 Des - 3 Jan'."""
    if not section:
        return None
    m = _SECTION_RANGE_RE.search(section)
    if not m:
        return None
    d1, mon1_raw, y1_raw, d2, mon2_raw, y2_raw = m.groups()
    m1 = _MONTH_MAP.get(mon1_raw.lower())
    m2 = _MONTH_MAP.get(mon2_raw.lower())
    if not m1 or not m2:
        return None

    y1 = int(y1_raw) if y1_raw else ref_date.year
    # Handle year wrap-around if section is in Dec while ref_date is Jan (or vice versa)
    if not y1_raw:
        if m1 >= 11 and ref_date.month <= 2:
            y1 = ref_date.year - 1
        elif m1 <= 2 and ref_date.month >= 11:
            y1 = ref_date.year + 1

    if y2_raw:
        y2 = int(y2_raw)
    else:
        y2 = y1 + 1 if m2 < m1 else y1

    try:
        start = date(y1, m1, int(d1))
        end = date(y2, m2, int(d2))
        return start, end
    except ValueError:
        return None


def resolve_target_date(
    query: str | None,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Resolve natural Indonesian/English schedule query into an exact WIB target date."""
    ref_dt = _now_wib(now)
    today = ref_dt.date()
    q = (query or "").strip().lower()

    if any(k in q for k in ("seminggu", "minggu ini", "jadwal lengkap", "semua jadwal", "full schedule", "this week", "all week")):
        return {
            "mode": "week",
            "target_date": today,
            "target_iso": today.isoformat(),
            "target_label": format_date_id(today),
            "weekday_idx": today.weekday(),
            "weekday_name": WEEKDAY_ID[today.weekday()],
            "reason": "full_week_requested",
        }

    # 1. Explicit ISO date (YYYY-MM-DD)
    m_iso = _EXPLICIT_ISO_RE.search(q)
    if m_iso:
        try:
            d = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return _date_payload(d, "explicit_iso")
        except ValueError:
            pass

    # 2. Explicit DD Month [YYYY]
    m_dm = _EXPLICIT_DAY_MON_RE.search(q)
    if m_dm:
        mon = _MONTH_MAP.get(m_dm.group(2).lower())
        if mon:
            yr = int(m_dm.group(3)) if m_dm.group(3) else today.year
            if not m_dm.group(3) and mon <= 2 and today.month >= 11:
                yr = today.year + 1
            try:
                d = date(yr, mon, int(m_dm.group(1)))
                return _date_payload(d, "explicit_day_month")
            except ValueError:
                pass

    # 3. Explicit DD/MM[/YYYY]
    m_dmy = _EXPLICIT_DMY_RE.search(q)
    if m_dmy:
        yr = int(m_dmy.group(3)) if m_dmy.group(3) else today.year
        try:
            d = date(yr, int(m_dmy.group(2)), int(m_dmy.group(1)))
            return _date_payload(d, "explicit_slash")
        except ValueError:
            pass

    # 4. Relative day keywords
    if re.search(r"\b(lusa|day after tomorrow)\b", q):
        return _date_payload(today + timedelta(days=2), "relative_lusa")
    if re.search(r"\b(besok|bsk|tomorrow)\b", q):
        return _date_payload(today + timedelta(days=1), "relative_besok")
    if re.search(r"\b(kemarin|kmrn|yesterday)\b", q):
        return _date_payload(today - timedelta(days=1), "relative_kemarin")
    if re.search(r"\b(hari ini|today|skrg|sekarang)\b", q):
        return _date_payload(today, "relative_today")

    # 5. Specific weekday name (e.g. "senin", "sabtu depan", "minggu", "rabu")
    next_week_mod = bool(re.search(r"\b(depan|next)\b", q))
    # Avoid treating "minggu depan" as Sunday unless "hari minggu" is stated
    if re.search(r"\bminggu\s+depan\b", q) and not re.search(r"\bhari\s+minggu\b", q):
        return _date_payload(today + timedelta(days=7), "relative_next_week")

    for name, idx in (
        ("senin", 0), ("monday", 0),
        ("selasa", 1), ("tuesday", 1),
        ("rabu", 2), ("wednesday", 2),
        ("kamis", 3), ("thursday", 3),
        ("jumat", 4), ("jum'at", 4), ("friday", 4),
        ("sabtu", 5), ("saturday", 5),
        ("minggu", 6), ("ahad", 6), ("sunday", 6),
    ):
        if re.search(rf"\b{re.escape(name)}\b", q):
            delta = (idx - today.weekday()) % 7
            if next_week_mod:
                delta = delta + 7 if delta == 0 else delta
            return _date_payload(today + timedelta(days=delta), f"weekday_{WEEKDAY_ID[idx].lower()}")

    # Default: today
    return _date_payload(today, "default_today")


def _date_payload(d: date, reason: str) -> dict[str, Any]:
    return {
        "mode": "day",
        "target_date": d,
        "target_iso": d.isoformat(),
        "target_label": format_date_id(d),
        "weekday_idx": d.weekday(),
        "weekday_name": WEEKDAY_ID[d.weekday()],
        "reason": reason,
    }


def evaluate_course_meeting_for_date(
    course: dict[str, Any],
    target_date: date,
) -> dict[str, Any]:
    """Evaluate a course's meet_links against an exact target_date — NEVER returns stale links as active."""
    raw_links = course.get("meet_links") or []
    if not isinstance(raw_links, list) or not raw_links:
        return {
            "status": "missing",
            "active_meet_url": None,
            "active_meet_title": None,
            "active_section": None,
            "expected_pertemuan": None,
            "latest_known": None,
            "advisory": (
                f"Belum ada link GMeet atau modul tatap maya di Kulon untuk {format_date_id(target_date)}. "
                "Kemungkinan dosen kirim manual di GC atau grup WhatsApp."
            ),
        }

    parsed_entries: list[dict[str, Any]] = []
    for entry in raw_links:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        title = str(entry.get("title") or "").strip()
        section = str(entry.get("section") or "").strip()
        rng = parse_moodle_section_range(section, target_date)
        m_num = extract_meeting_number(title) or extract_meeting_number(section)
        parsed_entries.append(
            {
                "url": url,
                "title": title,
                "section": section,
                "start": rng[0] if rng else None,
                "end": rng[1] if rng else None,
                "meeting_num": m_num,
            }
        )

    # 1. Exact date-range match: start <= target_date <= end
    for item in parsed_entries:
        if item["start"] and item["end"] and item["start"] <= target_date <= item["end"]:
            return {
                "status": "verified_current",
                "active_meet_url": item["url"] or None,
                "active_meet_title": item["title"] or "Google Meet",
                "active_section": item["section"],
                "expected_pertemuan": item["meeting_num"],
                "latest_known": {
                    "title": item["title"],
                    "section": item["section"],
                    "meeting_num": item["meeting_num"],
                },
                "advisory": (
                    f"Link GMeet terverifikasi aktif untuk {format_date_id(target_date)} "
                    f"(section {item['section']})."
                ),
            }

    # 2. Check dated entries that are stale (end < target_date) or future (start > target_date)
    dated = [x for x in parsed_entries if x["start"] and x["end"]]
    if dated:
        dated.sort(key=lambda x: x["end"], reverse=True)
        latest = dated[0]
        if target_date > latest["end"]:
            days_past = (target_date - latest["end"]).days
            weeks_ahead = max(1, (days_past + 6) // 7)
            expected_p = (
                latest["meeting_num"] + weeks_ahead
                if latest["meeting_num"] is not None
                else None
            )
            latest_label = (
                f"Pertemuan {latest['meeting_num']}"
                if latest["meeting_num"] is not None
                else (latest["title"] or "pertemuan sebelumnya")
            )
            expected_label = (
                f"Pertemuan {expected_p}"
                if expected_p is not None
                else f"pertemuan tanggal {format_date_id(target_date)}"
            )
            return {
                "status": "stale_only",
                "active_meet_url": None,  # Explicitly withheld so Friday NEVER gives an expired link
                "active_meet_title": None,
                "active_section": None,
                "expected_pertemuan": expected_p,
                "latest_known": {
                    "title": latest["title"],
                    "section": latest["section"],
                    "meeting_num": latest["meeting_num"],
                },
                "advisory": (
                    f"{expected_label} ({format_date_id(target_date)}) belum ada modul/link GMeet di Kulon. "
                    f"Yang terakhir ada cuma {latest_label} (section {latest['section']}). "
                    "Jangan pakai link lama — cek GC atau grup WhatsApp dosen."
                ),
            }
        # target_date < earliest start
        return {
            "status": "future_only",
            "active_meet_url": None,
            "active_meet_title": None,
            "active_section": None,
            "expected_pertemuan": None,
            "latest_known": {
                "title": latest["title"],
                "section": latest["section"],
                "meeting_num": latest["meeting_num"],
            },
            "advisory": (
                f"Belum ada link GMeet khusus tanggal {format_date_id(target_date)} "
                f"(link terdekat di Kulon untuk section {latest['section']})."
            ),
        }

    # 3. Link exists without parseable section date
    first = parsed_entries[0]
    return {
        "status": "unverified_no_date",
        "active_meet_url": first["url"] or None,
        "active_meet_title": first["title"] or "Google Meet",
        "active_section": first["section"] or None,
        "expected_pertemuan": first["meeting_num"],
        "latest_known": {
            "title": first["title"],
            "section": first["section"],
            "meeting_num": first["meeting_num"],
        },
        "advisory": "Link ada di Kulon tapi section tidak mencantumkan rentang tanggal; verifikasi dulu di GC/WA sebelum join.",
    }


def is_campus_activity_url(url: str) -> bool:
    from urllib.parse import parse_qs, urlsplit

    try:
        address = urlsplit(url)
    except ValueError:
        return False
    if address.scheme != "https" or address.netloc != "kuliahonline.undira.ac.id":
        return False
    if address.path not in {"/mod/assign/view.php", "/mod/forum/view.php", "/mod/quiz/view.php"}:
        return False
    ids = parse_qs(address.query).get("id", [])
    return len(ids) == 1 and re.fullmatch(r"[0-9]+", ids[0]) is not None


def find_campus_activity(campus_data: dict[str, Any] | None, url: str) -> dict[str, Any] | None:
    if not is_campus_activity_url(url):
        return None
    for course in (campus_data or {}).get("courses") or []:
        if not isinstance(course, dict):
            continue
        for kind in ("assignments", "quizzes", "forums"):
            for item in course.get(kind) or []:
                if isinstance(item, dict) and item.get("url") == url:
                    return {
                        "ok": True, "title": item.get("title") or "KULON activity", "url": url,
                        "course": course.get("subject") or course.get("fullname"),
                        "status": item.get("status"), "due": item.get("due_date_iso") or item.get("due_date_display"),
                        "body": str(item.get("description") or item.get("prompt_text") or "")[:6000],
                        "last_synced": (campus_data or {}).get("last_synced"),
                    }
    return None


def collect_pending_tasks(campus_data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Extract all pending/unsubmitted Kulon assignments, quizzes, and forums."""
    if not isinstance(campus_data, dict):
        return []
    pending: list[dict[str, Any]] = []
    for course in campus_data.get("courses") or []:
        if not isinstance(course, dict):
            continue
        subj = str(course.get("subject") or course.get("fullname") or "Mata Kuliah")
        day = str(course.get("day") or "")
        for kind in ("assignments", "quizzes", "forums"):
            for item in course.get(kind) or []:
                if not isinstance(item, dict):
                    continue
                if not item.get("needs_action"):
                    continue
                pending.append(
                    {
                        "course": subj,
                        "course_day": day,
                        "kind": kind.rstrip("s"),
                        "title": str(item.get("title") or "Item"),
                        "due": str(item.get("due_date_display") or item.get("due_date") or "-"),
                        "due_iso": item.get("due_date_iso"),
                        "status": str(item.get("status") or "pending"),
                        "url": str(item.get("url") or course.get("url") or ""),
                    }
                )
    # Sort items with explicit ISO deadlines first
    pending.sort(key=lambda x: (0 if x.get("due_iso") else 1, str(x.get("due_iso") or "9999"), x["course"]))
    return pending


def campus_preparation_candidates(
    campus_data: dict[str, Any] | None, *, last_success: float, now: datetime,
) -> list[dict[str, Any]]:
    """Offer short-lived preparation using only a recent, dated campus snapshot."""
    age = now.timestamp() - last_success
    if not 0 <= age <= 48 * 3600:
        return []
    by_url: dict[str, dict[str, Any]] = {}
    conflicting_urls: set[str] = set()
    for item in collect_pending_tasks(campus_data):
        url = item["url"]
        if not is_campus_activity_url(url):
            continue
        try:
            deadline = datetime.fromisoformat(str(item["due_iso"] or ""))
        except ValueError:
            continue
        if deadline.tzinfo is None:
            continue
        current = by_url.get(url)
        if current and current["due_at"] != deadline:
            conflicting_urls.add(url)
        by_url[url] = {"title": item["title"], "source_url": url, "due_at": deadline, "course": item["course"]}
    due_soon = [
        item for url, item in by_url.items()
        if url not in conflicting_urls and now < item["due_at"] <= now + timedelta(hours=48)
    ]
    due_soon.sort(key=lambda item: (item["due_at"], item["source_url"]))
    return [
        {**item, "due_at": item["due_at"].isoformat(), "observed_at": datetime.fromtimestamp(last_success, WIB).isoformat(),
         "reason": "KULON reports an open activity due within 48 hours.",
         "suggested_action": "Review the requirements and prepare a checklist."}
        for item in due_soon[:3]
    ]


def build_campus_briefing(
    campus_data: dict[str, Any] | None,
    *,
    query: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build a date-exact, anti-hallucination campus briefing for any query or day."""
    ref_dt = _now_wib(now)
    resolved = resolve_target_date(query, now=ref_dt)
    target_date: date = resolved["target_date"]
    weekday_idx: int = resolved["weekday_idx"]
    weekday_name: str = resolved["weekday_name"]
    is_sunday = weekday_idx == 6

    courses_raw = (campus_data or {}).get("courses") if isinstance(campus_data, dict) else []
    courses: list[dict[str, Any]] = [c for c in (courses_raw or []) if isinstance(c, dict)]

    # Build authoritative Mon-Sat master timetable sorted by day then time
    master_timetable: list[dict[str, Any]] = []
    for c in courses:
        d_idx = normalize_day_idx(str(c.get("day") or ""))
        master_timetable.append(
            {
                "day_idx": d_idx if d_idx is not None else 9,
                "day": WEEKDAY_ID[d_idx] if d_idx is not None else str(c.get("day") or "?"),
                "time": str(c.get("time") or "-"),
                "subject": str(c.get("subject") or c.get("fullname") or "Course"),
                "code": str(c.get("code") or ""),
                "lecturer": str(c.get("lecturer") or ""),
                "url": str(c.get("url") or ""),
                "_raw": c,
            }
        )
    master_timetable.sort(key=lambda x: (x["day_idx"], x["time"]))

    pending_tasks = collect_pending_tasks(campus_data)
    last_synced = str((campus_data or {}).get("last_synced") or "unknown") if isinstance(campus_data, dict) else "not synced"

    if resolved["mode"] == "week":
        # Build 7-day schedule starting from Monday of current week
        monday = ref_dt.date() - timedelta(days=ref_dt.date().weekday())
        week_days: list[dict[str, Any]] = []
        for offset in range(7):
            d = monday + timedelta(days=offset)
            day_courses = []
            for entry in master_timetable:
                if entry["day_idx"] == d.weekday():
                    meet_eval = evaluate_course_meeting_for_date(entry["_raw"], d)
                    day_courses.append(
                        {
                            "subject": entry["subject"],
                            "code": entry["code"],
                            "time": entry["time"],
                            "lecturer": entry["lecturer"],
                            "portal_url": entry["url"],
                            "meeting": meet_eval,
                        }
                    )
            week_days.append(
                {
                    "date_iso": d.isoformat(),
                    "date_label": format_date_id(d),
                    "weekday": WEEKDAY_ID[d.weekday()],
                    "is_sunday": d.weekday() == 6,
                    "classes": day_courses,
                }
            )
        return {
            "ok": True,
            "mode": "week",
            "today_label": format_date_id(ref_dt.date()),
            "last_synced": last_synced,
            "week": week_days,
            "pending_tasks": pending_tasks,
            "pending_count": len(pending_tasks),
        }

    # Single target date mode
    scheduled_classes: list[dict[str, Any]] = []
    if not is_sunday:
        for entry in master_timetable:
            if entry["day_idx"] == weekday_idx:
                meet_eval = evaluate_course_meeting_for_date(entry["_raw"], target_date)
                course_pending = [p for p in pending_tasks if p["course"] == entry["subject"]]
                scheduled_classes.append(
                    {
                        "subject": entry["subject"],
                        "code": entry["code"],
                        "time": entry["time"],
                        "lecturer": entry["lecturer"],
                        "portal_url": entry["url"],
                        "meeting": meet_eval,
                        "course_pending_tasks": course_pending,
                    }
                )

    # If Sunday (or no classes on target_date), compute next upcoming class day clearly separated
    next_class_preview: dict[str, Any] | None = None
    if is_sunday or not scheduled_classes:
        for offset in range(1, 8):
            cand_date = target_date + timedelta(days=offset)
            if cand_date.weekday() == 6:
                continue
            cand_courses = [e for e in master_timetable if e["day_idx"] == cand_date.weekday()]
            if cand_courses:
                next_class_preview = {
                    "date_iso": cand_date.isoformat(),
                    "date_label": format_date_id(cand_date),
                    "courses": [
                        {"subject": c["subject"], "time": c["time"], "code": c["code"]}
                        for c in cand_courses
                    ],
                }
                break

    return {
        "ok": True,
        "mode": "day",
        "today_iso": ref_dt.date().isoformat(),
        "today_label": format_date_id(ref_dt.date()),
        "target_iso": target_date.isoformat(),
        "target_label": format_date_id(target_date),
        "weekday": weekday_name,
        "is_sunday": is_sunday,
        "has_classes": len(scheduled_classes) > 0,
        "last_synced": last_synced,
        "classes": scheduled_classes,
        "pending_tasks": pending_tasks,
        "pending_count": len(pending_tasks),
        "next_class_preview": next_class_preview,
        "master_timetable": [
            {"day": e["day"], "time": e["time"], "subject": e["subject"], "code": e["code"]}
            for e in master_timetable
        ],
    }


def format_campus_briefing_for_prompt(briefing: dict[str, Any]) -> str:
    """Render a compact, zero-ambiguity Markdown block for Friday's system prompt."""
    lines: list[str] = [
        f"Today: {briefing.get('today_label')} | Kulon last synced: {briefing.get('last_synced')}",
    ]

    if briefing.get("mode") == "week":
        lines.append("FULL WEEK SCHEDULE (DATE-VERIFIED):")
        for day in briefing.get("week") or []:
            if day.get("is_sunday"):
                lines.append(f"- {day['date_label']}: LIBUR / TIDAK ADA KULIAH (Minggu)")
                continue
            cls_list = day.get("classes") or []
            if not cls_list:
                lines.append(f"- {day['date_label']}: Tidak ada kelas")
                continue
            for c in cls_list:
                m = c["meeting"]
                if m["status"] == "verified_current" and m["active_meet_url"]:
                    m_txt = f"GMeet VERIFIED ({m['active_meet_title']}, {m['active_section']}): {m['active_meet_url']}"
                else:
                    m_txt = f"GMeet {m['status'].upper()}: {m['advisory']}"
                lines.append(f"- {day['date_label']} {c['time']} — {c['subject']} ({c['code']}) | {m_txt}")
    else:
        lines.append(f"TARGET DATE QUERIED: {briefing.get('target_label')} (weekday: {briefing.get('weekday')})")
        if briefing.get("is_sunday"):
            lines.append("RESULT: HARI MINGGU — TIDAK ADA JADWAL KULIAH SAMA SEKALI. Jangan sebut kelas hari Sabtu/Senin sebagai jadwal hari Minggu; ingatkan tugas/kuis/forum pending saja.")
        elif not briefing.get("classes"):
            lines.append("RESULT: Tidak ada jadwal kuliah di tanggal ini.")
        else:
            lines.append("SCHEDULED CLASSES FOR TARGET DATE:")
            for c in briefing.get("classes") or []:
                m = c["meeting"]
                if m["status"] == "verified_current" and m["active_meet_url"]:
                    lines.append(
                        f"- {c['time']} | {c['subject']} ({c['code']}) · Dosen: {c['lecturer']}\n"
                        f"  GMeet STATUS: VERIFIED_CURRENT ({m['active_meet_title']} · section {m['active_section']}) -> {m['active_meet_url']}"
                    )
                else:
                    lines.append(
                        f"- {c['time']} | {c['subject']} ({c['code']}) · Dosen: {c['lecturer']}\n"
                        f"  GMeet STATUS: {m['status'].upper()} (NO ACTIVE LINK FOR THIS DATE) -> {m['advisory']}"
                    )
        if briefing.get("next_class_preview"):
            nxt = briefing["next_class_preview"]
            cnames = ", ".join(f"{x['subject']} ({x['time']})" for x in nxt["courses"])
            lines.append(f"NEXT CLASS DAY PREVIEW (bukan hari yang ditanya): {nxt['date_label']} -> {cnames}")

    pending = briefing.get("pending_tasks") or []
    if pending:
        lines.append(f"PENDING KULON TASKS/QUIZZES/FORUMS ({len(pending)} belum dikerjakan):")
        for p in pending[:10]:
            lines.append(
                f"- [{p['course']} | {p['kind']}] {p['title']} (due: {p['due']}) -> {p['url']}"
            )
    else:
        lines.append("PENDING KULON TASKS: Semua tugas/kuis/forum di Kulon sudah dikerjakan (0 pending).")

    master = briefing.get("master_timetable") or []
    if master:
        compact_tt = " | ".join(f"{e['day']} {e['time']} {e['subject']}" for e in master)
        lines.append(f"MASTER TIMETABLE (SENIN-SABTU): {compact_tt}")

    return "\n".join(lines)
