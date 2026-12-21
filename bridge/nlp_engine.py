"""
Phase 1 — Friday Structured Conversational NLP Foundation (`nlp_engine.py`).

Upgrades Friday's natural-language understanding from single-intent regex parsing
to a deterministic, versioned, multi-entity structured extraction & validation
pipeline that composes AOI's existing `task_intelligence.py` temporal engine
WITHOUT duplicating databases, schedulers, or task stores.

Capabilities:
- Indonesian / English / code-switching slang, typo, currency & time idiom normalization.
- Multi-intent clause segmentation (preserving parent-child reminder offsets & inherited dates).
- Versioned structured extraction schema (`schema_version = "1.0"`):
  tasks[], subtasks[], events[], reminders[], recurrence_rules[], notes[], ideas[],
  transactions[], conditions[], dependencies[], entity_references[],
  clarification_requests[], action_plan[], confidence_by_field, idempotency_key.
- Deterministic validation (strict enums, positive amounts, bounded confidence, zero invented IDs).
- Stateful multi-turn pending clarification slot-filling (`PendingClarificationManager`).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from task_intelligence import (
    DEFAULT_TZ,
    resolve_temporal_expression,
)

SCHEMA_VERSION = "1.0"

VALID_INTENTS: frozenset[str] = frozenset(
    {
        "CREATE_TASK",
        "CREATE_EVENT",
        "CREATE_REMINDER",
        "CREATE_RECURRING_TASK",
        "UPDATE_TASK",
        "RESCHEDULE_TASK",
        "COMPLETE_TASK",
        "DELETE_TASK",
        "MUTE_REMINDER",
        "SNOOZE_REMINDER",
        "ACK_REMINDER",
        "CANCEL_REMINDER",
        "COMPLETE_REMINDER",
        "RESCHEDULE_REMINDER",
        "UPDATE_REMINDER_ESCALATION",
        "LIST_TASKS",
        "CHECK_AVAILABILITY",
        "BREAKDOWN_TASK",
        "CAPTURE_NOTE",
        "CAPTURE_IDEA",
        "RECORD_TRANSACTION",
        "CREATE_CONDITION",
        "NO_OP_NEGATED",
        "NO_OP_HYPOTHETICAL",
        "CONVERSATION",
    }
)

# ── Layer 1 & 8: Normalization Patterns ───────────────────────────────────────

_TYPO_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bingetn\b", re.I), "ingetin"),
    (re.compile(r"\bngingetin\b", re.I), "ingetin"),
    (re.compile(r"\bbesk\b", re.I), "besok"),
    (re.compile(r"\bskrispi\b", re.I), "skripsi"),
    (re.compile(r"\bremindr\b", re.I), "reminder"),
    (re.compile(r"\bcatetn\b", re.I), "catetin"),
    (re.compile(r"\btodolist\b", re.I), "todo"),
]

_IDIOM_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bntar\s+mal[ae]m\b", re.I), "nanti malam"),
    (re.compile(r"\bntar\s+sore\b", re.I), "nanti sore"),
    (re.compile(r"\babis\s+magh?rib\b", re.I), "jam 18:30"),
    (re.compile(r"\bhabis\s+magh?rib\b", re.I), "jam 18:30"),
    (re.compile(r"\babis\s+isya\b", re.I), "jam 19:30"),
    (re.compile(r"\bhabis\s+isya\b", re.I), "jam 19:30"),
    (re.compile(r"\babis\s+subuh\b", re.I), "jam 05:30"),
    (re.compile(r"\bsetengah\s+jam\b", re.I), "30 menit"),
    (re.compile(r"\bseperempat\s+jam\b", re.I), "15 menit"),
]

_NEGATION_RE = re.compile(
    r"\b(jangan\s+(?:hapus|delete|buang|bikin|buat|catet|catat|simpan|ubah|pindahin|reschedule|archive|gabungin|merge)|"
    r"gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|tak\s+perlu|"
    r"don'?t\s+(?:delete|remove|create|add|save|change|reschedule|archive|merge)|"
    r"never\s*mind|gak\s+jadi|ga\s+jadi|nggak\s+jadi)\b",
    re.I,
)

_MUTE_REMINDER_RE = re.compile(
    r"\b(jangan\s+ingetin|stop\s+reminding|matikan\s+pengingat|mute\s+reminder|berhenti\s+ingetin)\b",
    re.I,
)

_HYPOTHETICAL_RE = re.compile(
    r"\b(kalau\s+misal(?:nya)?|misal(?:nya)?\s+(?:besok|nanti|gw|gue|aku|kita)|seandainya|"
    r"what\s+if|suppose\s+i|hypothetically|just\s+in\s+case)\b",
    re.I,
)

_CASUAL_GREETING_RE = re.compile(
    r"^\s*(?:halo|hallo|hello|hi|hai|hey|apa\s+kabar|gimana\s+kabar|how\s+are\s+you|makasih|terima\s+kasih|thanks|thank\s+you)\b",
    re.I,
)

_IDEA_RE = re.compile(
    r"\b(catet(?:in)?\s+ide|catat\s+ide|ide\s+(?:gw|gua|aku|saya|baru)|save\s+(?:this\s+)?idea|punya\s+ide)\b",
    re.I,
)

_NOTE_RE = re.compile(
    r"\b(catet(?:in)?\s+(?:catatan|note)|simpan\s+catatan|quick\s+note|save\s+note|take\s+a\s+note)\b",
    re.I,
)

_CONDITION_RE = re.compile(
    r"(?:(?P<lead_when>[^,]+?)\s*,\s*)?\b(?:kalau|kalo|jika|if)\s+(?:sampai\s+|sampe\s+|by\s+)?"
    r"(?:(?P<when>[^,]+?)\s+)?(?:belum\s+(?:selesai|kelar|done|pulang|berangkat|bayar|kirim|ada\s+balasan|terkirim|bangun)|"
    r"(?:not|haven'?t|hasn'?t)\s+(?:done|finished|home|replied|paid|sent))(?P<when_tail>[^,]*?)"
    r"(?:\s*,\s*(?P<then>.+))?$",
    re.I,
)

_WAKE_UP_RE = re.compile(
    r"\b(bangunin|bangunkan|wake\s+(?:me\s+)?up|alarm\s+bangun|morning\s+alarm)\b",
    re.I,
)

_PHONE_RING_RE = re.compile(
    r"\b(ring\s+(?:hp|hape|phone|my\s+phone|telepon)|telepon\s+(?:gw|gua|aku|saya|hp)|"
    r"telpon\s+(?:gw|gua|aku|saya|hp)|call\s+(?:me|my\s+phone)|missed?\s*call|misscall|miscall|flash\s+call)\b",
    re.I,
)

_ESCALATION_FOLLOWUP_RE = re.compile(
    r"\b(?:kalau|kalo|jika|if)\b[^.!?]*\b(?:belum\s+(?:gw\s+|gua\s+|aku\s+|saya\s+)?(?:ack(?:nowledge)?|baca|balas|jawab|bangun)|"
    r"(?:not|haven'?t)\s+(?:ack(?:nowledged)?|replied|woken))\b[^.!?]*"
    r"\b(?:ring\s+(?:hp|hape|phone)|misscall|miscall|missed?\s*call|telepon|telpon|call\s+(?:me|my\s+phone)|flash\s+call)\b",
    re.I,
)

_WEATHER_CONDITION_RE = re.compile(
    r"\b(?:kalau|kalo|jika|if)\s+(?:(?:nanti|besok|pagi\s+ini|siang\s+ini|sore\s+ini|malam\s+ini)\s+)?"
    r"(?P<weather>hujan(?:\s+deras)?|gerimis|badai|banjir|rain(?:s|ing)?|storms?)\b(?:\s*,\s*(?P<then>.+))?",
    re.I,
)

_NEGATED_DATE_RESCHEDULE_RE = re.compile(
    r"\b(?:besok|hari\s+ini|lusa|senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|tomorrow|today)\s+jangan\b|"
    r"\b(?:jangan|bukan)\s+(?:besok|hari\s+ini|lusa|tomorrow|today)\b",
    re.I,
)

_REMINDER_VERB_RE = re.compile(
    r"\b(ingetin|ingatkan|remind(?:\s+me)?|reminder|pengingat|jangan\s+lupa|bangunin|bangunkan|wake\s+(?:me\s+)?up)\b",
    re.I,
)

_SNOOZE_REMINDER_RE = re.compile(
    r"\b(?:snooze|tunda\s+(?:pengingat|reminder)|ingetin\s+lagi\s+(?:dalam\s+)?\d+|remind\s+me\s+again\s+in)\b",
    re.I,
)

_ACK_REMINDER_RE = re.compile(
    r"\b(?:ack(?:nowledge)?\s+(?:the\s+)?(?:reminder|pengingat)|"
    r"(?:sudah|udah)\s+(?:gw\s+|gua\s+|aku\s+)?(?:baca|lihat|terima|ack)\s+(?:reminder|pengingat)|"
    r"(?:reminder|pengingat)(?:nya)?\s+(?:sudah|udah)\s+(?:gw\s+|gua\s+|aku\s+)?(?:baca|ack|terima))\b",
    re.I,
)

_CANCEL_REMINDER_RE = re.compile(
    r"\b(?:cancel|batal(?:in|kan)?|hapus|delete|remove)\s+(?:the\s+)?(?:reminder|pengingat)\b|"
    r"\b(?:reminder|pengingat)\s+(?:yang\s+tadi|itu|terakhir|sebelumnya)\s+(?:batal(?:in|kan)?|cancel|hapus)\b",
    re.I,
)

_COMPLETE_REMINDER_RE = re.compile(
    r"\b(?:complete|selesai(?:kan)?|mark\s+(?:as\s+)?done|tandai\s+selesai)\s+(?:the\s+)?(?:reminder|pengingat)\b|"
    r"\b(?:reminder|pengingat)\b[^.!?]*\b(?:udah\s+selesai|sudah\s+selesai|udah\s+kelar|sudah\s+kelar|done)\b|"
    r"\b(?:yang\s+tadi|yang\s+barusan|tadi\s+itu|that\s+one|previous\s+one)\b[^.!?]*\b(?:udah\s+selesai|sudah\s+selesai|udah\s+kelar|sudah\s+kelar|udah\s+done|sudah\s+done|beres|done)\b",
    re.I,
)

_RESCHEDULE_REMINDER_RE = re.compile(
    r"\b(?:reschedule|pindah(?:in|kan)?|geser|ubah|ganti|undur)\s+(?:the\s+)?(?:reminder|pengingat)\b",
    re.I,
)

_DEFAULT_WAKE_UP_ESCALATION: list[dict[str, Any]] = [
    {"delay_min": 0, "channel": "telegram", "require_ack": True},
    {"delay_min": 3, "channel": "desktop", "require_ack": True},
    {"delay_min": 5, "channel": "phone_call", "require_ack": True},
    {"delay_min": 10, "channel": "telegram", "require_ack": False},
]

_EVENT_CUE_RE = re.compile(
    r"\b(ada\s+(?:kelas|meeting|rapat|kuliah|ujian|presentasi|interview|jadwal|acara)|kelas\s+jam|meeting\s+jam)\b",
    re.I,
)

_AVAILABILITY_RE = re.compile(
    r"\b(waktu\s+kosong|free\s+time|slot\s+kosong|ada\s+kosong|available\s+(?:tomorrow|today|besok))\b",
    re.I,
)

_BREAKDOWN_RE = re.compile(
    r"\b(bagi\s+.+\s+jadi\s+beberapa\s+bagian|(?:bikin|buat|create)\s+breakdown|pecah\s+.+\s+jadi\s+subtask)\b",
    re.I,
)

_RESCHEDULE_RE = re.compile(
    r"\b(geser|pindahin|pindahkan|undur|tunda|reschedule|postpone|move)\b",
    re.I,
)

_LIST_TASKS_RE = re.compile(
    r"\b(apa\s+aja\s+yang\s+belum|belum\s+gw\s+kerjain|daftar\s+(?:task|tugas|todo)|list\s+(?:my\s+)?tasks?|what(?:'s| is)\s+left|overdue|kelewat)\b",
    re.I,
)

_REMINDER_OFFSET_ONLY_RE = re.compile(
    r"^\s*(?:ingetin|ingatkan|remind(?:\s+me)?)\s+(?:gw\s+|gua\s+|aku\s+)?(?:(\d+)\s*(menit|min|jam|hour)|setengah\s+jam|seperempat\s+jam)\s*(?:sebelum(?:nya)?|before)\s*$",
    re.I,
)

_REMINDER_CLOCK_ONLY_RE = re.compile(
    r"^\s*(?:ingetin|ingatkan|remind(?:\s+me)?)\s+(?:gw\s+|gua\s+|aku\s+)?(?:jam|pukul|at)\s+\d{1,2}(?:[:.]\d{2})?(?:\s*(?:pagi|siang|sore|malam|malem|am|pm|wib))?\s*$",
    re.I,
)

_EXPENSE_VERB_RE = re.compile(
    r"\b(beli|bayar|habis|keluar\s+uang|spent|bought|paid|jajan|ongkos)\b",
    re.I,
)

_INCOME_VERB_RE = re.compile(
    r"\b(terima|dapat|dapet|gaji|masuk\s+uang|received|earned|income)\b",
    re.I,
)

_CURRENCY_ITEM_RE = re.compile(
    r"(?P<label>[a-zA-Z][a-zA-Z0-9\s]{1,28}?)\s+(?:rp\.?\s*)?(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>jt|juta|rb|ribu|k|rupiah|idr|usd|\$)\b",
    re.I,
)

_DATE_CONTEXT_RE = re.compile(
    r"\b(besok|lusa|hari\s+ini|today|tomorrow|senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
    re.I,
)

_AMBIGUOUS_HOUR_RE = re.compile(
    r"\b(?:jam|pukul|at)\s+(\d{1,2})(?!\s*:\s*\d{2})(?!\s*(?:pagi|siang|sore|malam|am|pm|wib|wita|wit))\b",
    re.I,
)

_SLOT_PERIOD_MAP: dict[str, tuple[int, int]] = {
    "pagi": (8, 0),
    "morning": (8, 0),
    "siang": (13, 0),
    "noon": (12, 0),
    "sore": (16, 0),
    "afternoon": (16, 0),
    "malam": (20, 0),
    "malem": (20, 0),
    "evening": (19, 0),
    "night": (20, 0),
}


def normalize_conversational_text(raw: str) -> str:
    """Normalize informal Indonesian/English typos and time idioms without losing meaning."""
    text = (raw or "").strip()
    if not text:
        return ""
    for pat, repl in _TYPO_MAP:
        text = pat.sub(repl, text)
    for pat, repl in _IDIOM_MAP:
        text = pat.sub(repl, text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def parse_currency_amount(num_str: str, unit: str) -> tuple[float, str]:
    """Convert Indonesian/English compact currency amounts (`35rb`, `1.5jt`, `$25`) into (amount, currency)."""
    cleaned_num = num_str.replace(",", ".")
    val = float(cleaned_num)
    u = (unit or "").strip().lower()
    if u in ("jt", "juta"):
        return round(val * 1_000_000, 2), "IDR"
    if u in ("rb", "ribu", "k"):
        return round(val * 1_000, 2), "IDR"
    if u in ("$", "usd"):
        return round(val, 2), "USD"
    return round(val, 2), "IDR"


def _extract_transactions(text: str) -> list[dict[str, Any]]:
    """Extract one or more expense/income transactions from natural text."""
    is_expense = bool(_EXPENSE_VERB_RE.search(text))
    is_income = bool(_INCOME_VERB_RE.search(text))
    if not is_expense and not is_income:
        return []

    direction = "income" if (is_income and not is_expense) else "expense"
    # Strip leading subject/verb preamble before scanning item+amount pairs
    body = re.sub(
        r"^(?:(?:gw|gua|aku|saya|i)\s+)?(?:tadi\s+|barusan\s+)?(?:beli|bayar|habis|jajan|spent|bought|paid|terima|dapat|dapet|received)\s+",
        "",
        text,
        flags=re.I,
    )
    segments = re.split(r"\s*(?:,|\bsama\b|\bdan\b|\band\b|\bplus\b)\s*", body, flags=re.I)
    txs: list[dict[str, Any]] = []
    for seg in segments:
        seg = seg.strip(" .!?")
        if not seg:
            continue
        m = _CURRENCY_ITEM_RE.search(seg)
        if not m:
            continue
        label = re.sub(r"^(?:buat|untuk|for|beli|bayar)\s+", "", m.group("label").strip(), flags=re.I).strip()
        amount, currency = parse_currency_amount(m.group("num"), m.group("unit"))
        if amount <= 0 or not label:
            continue
        cat = "food" if re.search(r"\b(makan|kopi|minum|bakso|nasi|lunch|dinner|coffee)\b", label, re.I) else (
            "transport" if re.search(r"\b(bensin|grab|gojek|parkir|tol|fuel|uber)\b", label, re.I) else (
                "utilities" if re.search(r"\b(listrik|internet|wifi|air|pulsa|kuota)\b", label, re.I) else "general"
            )
        )
        txs.append(
            {
                "title": label,
                "amount": amount,
                "currency": currency,
                "direction": direction,
                "category": cat,
                "confidence": 0.9,
            }
        )
    return txs


def segment_clauses(normalized_text: str) -> list[str]:
    """
    Segment a conversational message into independent actionable clauses while
    preserving single-intent phrases (e.g. 'meeting sama dosen') intact.
    """
    if not normalized_text:
        return []
    # Do not split conditional or weather-conditional sentences on their internal comma
    if _CONDITION_RE.search(normalized_text) or _WEATHER_CONDITION_RE.search(normalized_text):
        return [normalized_text]
    # Do not split pure multi-item finance statements (handled by _extract_transactions)
    if _extract_transactions(normalized_text):
        return [normalized_text]
    # Do not split idea/note capture sentences on their internal comma
    if _IDEA_RE.search(normalized_text) or _NOTE_RE.search(normalized_text):
        return [normalized_text]

    raw_parts = re.split(
        r"\s*(?:;\s*|,\s*(?:terus|lalu|kemudian|dan|and\s+then|and|then)\s+|\s+(?:terus|lalu|kemudian|and\s+then)\s+|"
        r"\s+(?:dan|and)\s+(?=(?:jam\s+\d|pukul\s+\d|at\s+\d|ingetin\b|ingatkan\b|remind\b))|"
        r",\s+(?=(?:ingetin|ingatkan|remind|jam\s+\d|tiap\s+|setiap\s+|every\s+|besok\b|senin\b|selasa\b|rabu\b|kamis\b|jumat\b|sabtu\b|minggu\b)))",
        normalized_text,
        flags=re.I,
    )
    parts = [p.strip(" ,.") for p in raw_parts if p and p.strip(" ,.")]
    return parts if parts else [normalized_text]


def _clean_entity_title(clause: str, *, allow_fallback: bool = True) -> str:
    """Extract a clean, concise human-readable title from a single clause."""
    _d = r"(?:senin|selasa|rabu|kamis|jum'?at|sabtu|minggu|ahad|monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    t = clause.strip(" .!?")
    t = re.sub(
        r"^(?:(?:besok|lusa|hari\s+ini|nanti)\s+)?(?:(?:pagi|siang|sore|malam|malem)\s+)?",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        rf"^(?:(?:tiap|setiap|every)\s+(?:hari\s+)?{_d}\s*(?:sampai(?:\s+dengan)?|s\.?d\.?|hingga|to|-|–)\s*{_d}(?:\s+(?:pagi|siang|sore|malam|malem))?\s*)",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        rf"^(?:(?:tiap|setiap|every)\s+(?:hari|{_d}(?:\s*(?:,|dan|and|&)\s*{_d})*)(?:\s+(?:pagi|siang|sore|malam|malem))?\s*)",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"^(?:(?:gw|gua|aku|saya|i)\s+)?(?:mau|harus|perlu|ada|need\s+to|have\s+to|want\s+to)\s+",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"^(?:ingetin|ingatkan|remind(?:\s+me)?|catet(?:in)?|catat)\s+(?:gw\s+|gua\s+|aku\s+)?(?:buat\s+|untuk\s+|to\s+)?",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(r"\b(?:jam|pukul|at)\s+\d{1,2}(?:[:.]\d{2})?\s*(?:pagi|siang|sore|malam|malem|am|pm|wib)?\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:besok|lusa|hari\s+ini|nanti\s+(?:pagi|siang|sore|malam|malem))\b", "", t, flags=re.I)
    t = re.sub(r"\b(?:ingetin|ingatkan|remind)\s+\d+\s*(?:menit|jam)\s*(?:sebelum(?:nya)?|before)\b", "", t, flags=re.I)
    t = re.sub(r"^\s*(?:(?:gw|gua|aku|saya|i)\s+)?(?:mau|harus|perlu|ada)\s+", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" ,.-")
    if not t:
        return clause.strip(" .!?")[:80] if allow_fallback else ""
    return t[0].upper() + t[1:]


def _detect_ambiguous_hour(clause: str) -> str | None:
    """Return an ambiguity reason if the clause specifies an ambiguous 12-hour clock like 'jam 7' without pagi/malam."""
    m = _AMBIGUOUS_HOUR_RE.search(clause)
    if not m:
        return None
    hour = int(m.group(1))
    if 1 <= hour <= 11:
        # Check if clause already mentions pagi/siang/sore/malam anywhere nearby
        if re.search(r"\b(pagi|siang|sore|malam|malem|morning|afternoon|evening|night|am|pm)\b", clause, re.I):
            return None
        return f"Jam {hour} pagi atau jam {hour} malam?"
    return None


def _compute_idempotency_key(
    normalized_text: str,
    ref_day: str,
    intents: list[str],
    *,
    ref_minute_bucket: str | None = None,
) -> str:
    bucket = ref_day
    if ref_minute_bucket and re.search(
        r"\b(?:(?:dalam|in)\s+(?:\d+|satu|dua|tiga|empat|lima|enam|one|two|three|four|five|six|a|an)\s+(?:menit|mins?|minutes?|jam|hours?)|"
        r"(?:\d+|satu|dua|tiga|empat|lima|enam|one|two|three|four|five|six)\s+(?:menit|mins?|minutes?|jam|hours?)\s+(?:lagi|from\s+now))\b",
        normalized_text,
        re.I,
    ):
        bucket = ref_minute_bucket
    canonical = json.dumps(
        {"v": SCHEMA_VERSION, "day": bucket, "intents": intents, "text": normalized_text.lower()},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def extract_structured_intent(
    raw_text: str,
    *,
    now: datetime | None = None,
    tz: Any = DEFAULT_TZ,
    source_message_id: str | None = None,
) -> dict[str, Any]:
    """
    Core Phase 1 structured NLP extractor.
    Returns a strict versioned JSON-compatible dictionary (`schema_version = "1.0"`).
    """
    ref_now = now or datetime.now(tz)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=tz)
    ref_local = ref_now.astimezone(tz)
    ref_day = ref_local.date().isoformat()
    ref_minute_bucket = ref_local.strftime("%Y-%m-%dT%H:%M")
    normalized = normalize_conversational_text(raw_text)

    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "source_message_id": source_message_id,
        "reference_time_iso": ref_now.isoformat(),
        "timezone": str(tz),
        "normalized_text": normalized,
        "intents": [],
        "tasks": [],
        "subtasks": [],
        "events": [],
        "reminders": [],
        "recurrence_rules": [],
        "notes": [],
        "ideas": [],
        "transactions": [],
        "conditions": [],
        "dependencies": [],
        "entity_references": [],
        "clarification_requests": [],
        "action_plan": [],
        "confidence_by_field": {},
        "overall_confidence": 0.0,
        "needs_confirmation": False,
        "idempotency_key": "",
    }

    if not normalized:
        result["intents"] = ["CONVERSATION"]
        result["idempotency_key"] = _compute_idempotency_key("", ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 1. Reminder mute ("Jangan ingetin gw soal itu lagi") -> mute reminder, NEVER delete task!
    if _MUTE_REMINDER_RE.search(normalized):
        result["intents"] = ["MUTE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "mute_reminder", "delete_task": False})
        result["confidence_by_field"] = {"intent": 0.95}
        result["overall_confidence"] = 0.95
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 2. Explicit negation -> clause-scoped when compound contrast sentence has a positive reminder clause,
    #    otherwise hard NO_OP_NEGATED.
    if _NEGATION_RE.search(normalized):
        contrast_parts = [
            p.strip(" ,.")
            for p in re.split(r"\s*(?:;\s*|,\s*(?:tapi|tetapi|namun|but)\s+|\s+(?:tapi|tetapi|namun|but)\s+)", normalized, flags=re.I)
            if p and p.strip(" ,.")
        ]
        positive_parts = [
            p for p in contrast_parts
            if not _NEGATION_RE.search(p) and (_REMINDER_VERB_RE.search(p) or _EVENT_CUE_RE.search(p))
        ]
        if len(contrast_parts) > 1 and positive_parts:
            normalized = "; ".join(positive_parts)
            result["normalized_text"] = normalized
        else:
            result["intents"] = ["NO_OP_NEGATED"]
            result["confidence_by_field"] = {"intent": 0.98}
            result["overall_confidence"] = 0.98
            result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
            return result

    # 3. Hypothetical -> hard NO_OP_HYPOTHETICAL
    if _HYPOTHETICAL_RE.search(normalized):
        result["intents"] = ["NO_OP_HYPOTHETICAL"]
        result["confidence_by_field"] = {"intent": 0.95}
        result["overall_confidence"] = 0.95
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 3b. Pure casual greeting / smalltalk (e.g. "Halo Friday, apa kabar hari ini?") -> CONVERSATION, zero mutations!
    if _CASUAL_GREETING_RE.search(normalized) and not re.search(
        r"\b(ingetin|ingatkan|remind|reminder|pengingat|bangunin|catet|catat|todo|task|kelas|meeting|jadwal|beli|bayar|tiap|setiap|every)\b",
        normalized,
        re.I,
    ):
        result["intents"] = ["CONVERSATION"]
        result["confidence_by_field"] = {"intent": 0.94}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 3c. Explicit reminder lifecycle intents (Ack, Snooze, Cancel, Complete, Reschedule specific reminder)
    if _ACK_REMINDER_RE.search(normalized):
        result["intents"] = ["ACK_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "ack_reminder", "raw": normalized})
        result["confidence_by_field"] = {"intent": 0.94}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    if _SNOOZE_REMINDER_RE.search(normalized):
        temp_sn = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
        m_sn_min = re.search(r"\b(\d{1,3})\s*(menit|mins?|minutes?|jam|hours?)\b", normalized, re.I)
        snooze_min = 15
        if m_sn_min:
            n_val = int(m_sn_min.group(1))
            snooze_min = n_val * 60 if m_sn_min.group(2).lower().startswith(("jam", "hour")) else n_val
        result["intents"] = ["SNOOZE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append(
            {"action": "snooze_reminder", "minutes": snooze_min, "until_ms": temp_sn.due_at_ms}
        )
        result["confidence_by_field"] = {"intent": 0.94, "time": 0.92 if m_sn_min or temp_sn.has_time else 0.78}
        result["overall_confidence"] = 0.93
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    if _CANCEL_REMINDER_RE.search(normalized):
        result["intents"] = ["CANCEL_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "cancel_reminder", "raw": normalized})
        result["confidence_by_field"] = {"intent": 0.95}
        result["overall_confidence"] = 0.95
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    if _COMPLETE_REMINDER_RE.search(normalized):
        result["intents"] = ["COMPLETE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "complete_reminder", "raw": normalized})
        result["confidence_by_field"] = {"intent": 0.94}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    if _RESCHEDULE_REMINDER_RE.search(normalized):
        temp_rr = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
        ambig_q = _detect_ambiguous_hour(normalized)
        result["intents"] = ["RESCHEDULE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "reschedule_reminder", "due_at_ms": temp_rr.due_at_ms, "raw": normalized})
        time_conf = 0.45 if ambig_q else (0.93 if temp_rr.has_time else 0.55)
        result["confidence_by_field"] = {"intent": 0.94, "time": time_conf}
        result["overall_confidence"] = round((0.94 + time_conf) / 2, 2)
        if ambig_q:
            result["clarification_requests"].append({"field": "time", "question": ambig_q})
        elif not temp_rr.has_time and not temp_rr.has_date:
            result["clarification_requests"].append({"field": "time", "question": "Mau dipindah ke tanggal dan jam berapa?"})
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 3d. Contextual phone-call escalation follow-up ("Kalau belum gw acknowledge, misscall lagi sekali.")
    if _ESCALATION_FOLLOWUP_RE.search(normalized) and not _WAKE_UP_RE.search(normalized):
        result["intents"] = ["UPDATE_REMINDER_ESCALATION"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append(
            {"action": "attach_phone_escalation", "allow_phone_call": True, "raw": normalized}
        )
        result["confidence_by_field"] = {"intent": 0.93}
        result["overall_confidence"] = 0.93
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 3e. Negated-date reschedule ("Besok jangan, pindahin ke Jumat.")
    if _RESCHEDULE_RE.search(normalized) and _NEGATED_DATE_RESCHEDULE_RE.search(normalized):
        target_clause = _NEGATED_DATE_RESCHEDULE_RE.sub("", normalized).strip(" ,.;")
        temp_nr = resolve_temporal_expression(target_clause, now=ref_now, tz=tz)
        ambig_q = _detect_ambiguous_hour(target_clause)
        result["intents"] = ["RESCHEDULE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append(
            {
                "action": "reschedule_reminder",
                "due_at_ms": temp_nr.due_at_ms,
                "has_date": temp_nr.has_date,
                "has_time": temp_nr.has_time,
                "raw": normalized,
            }
        )
        time_conf = 0.45 if ambig_q else (0.93 if (temp_nr.has_time or temp_nr.has_date) else 0.55)
        result["confidence_by_field"] = {"intent": 0.94, "time": time_conf}
        result["overall_confidence"] = round((0.94 + time_conf) / 2, 2)
        if ambig_q:
            result["clarification_requests"].append({"field": "time", "question": ambig_q})
        elif not temp_nr.has_time and not temp_nr.has_date:
            result["clarification_requests"].append({"field": "time", "question": "Mau dipindah ke tanggal dan jam berapa?"})
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 4. Idea / Note capture (must NOT become tasks!)
    if _IDEA_RE.search(normalized):
        clean_idea = re.sub(
            r"^.*?\b(?:catet(?:in)?\s+ide|catat\s+ide|ide\s+(?:gw|gua|aku|saya|baru)|save\s+(?:this\s+)?idea|punya\s+ide)\b[,:\s]*",
            "",
            normalized,
            flags=re.I,
        ).strip(" .!?")
        result["intents"] = ["CAPTURE_IDEA"]
        result["ideas"].append({"title": clean_idea or normalized, "tags": ["idea"], "confidence": 0.95})
        result["action_plan"].append({"action": "capture_idea", "target_store": "second_brain"})
        result["confidence_by_field"] = {"intent": 0.95, "title": 0.92}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    if _NOTE_RE.search(normalized):
        clean_note = re.sub(
            r"^.*?\b(?:catet(?:in)?\s+(?:catatan|note)|simpan\s+catatan|quick\s+note|save\s+note|take\s+a\s+note)\b[,:\s]*",
            "",
            normalized,
            flags=re.I,
        ).strip(" .!?")
        result["intents"] = ["CAPTURE_NOTE"]
        result["notes"].append({"title": clean_note or normalized, "tags": ["note"], "confidence": 0.94})
        result["action_plan"].append({"action": "capture_note", "target_store": "second_brain"})
        result["confidence_by_field"] = {"intent": 0.94, "title": 0.9}
        result["overall_confidence"] = 0.92
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 5. Financial transactions ("Gw tadi beli makan 35 ribu sama bensin 50 ribu")
    #    IMPORTANT: Do NOT hijack future bill reminders ("Ingetin bayar kos 1.5jt besok jam 9") as past expenses!
    txs = _extract_transactions(normalized)
    if txs:
        is_future_reminder_with_amount = False
        if _REMINDER_VERB_RE.search(normalized):
            t_chk = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
            if t_chk.has_date or t_chk.has_time or t_chk.recurrence:
                is_future_reminder_with_amount = True
        if not is_future_reminder_with_amount:
            result["intents"] = ["RECORD_TRANSACTION"]
            result["transactions"] = txs
            result["needs_confirmation"] = True  # Layer 17: financial capture requires explicit confirmation
            result["action_plan"].append(
                {"action": "record_transactions", "count": len(txs), "requires_confirmation": True}
            )
            result["confidence_by_field"] = {"intent": 0.93, "amount": 0.95, "currency": 0.95}
            result["overall_confidence"] = 0.94
            result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
            return result

    # 5b. Wake-up + phone-ring escalation pattern (e.g. "Besok jam 7 bangunin gw. Kalau belum gw acknowledge, coba ring HP gw.")
    wants_phone_ring = bool(_PHONE_RING_RE.search(normalized))
    if _WAKE_UP_RE.search(normalized):
        # Strip trailing escalation sentence ("Kalau belum ... ring HP gw") before temporal/title parsing
        primary_wake = re.split(
            r"(?:[.!?]\s+|\s*,\s*)(?=(?:kalau|kalo|jika|if)\b)",
            normalized,
            maxsplit=1,
            flags=re.I,
        )[0].strip(" .!?")
        # Wake-up hours 4..10 without explicit period naturally mean morning ("pagi")
        m_wake_hr = _AMBIGUOUS_HOUR_RE.search(primary_wake)
        wake_parse_text = primary_wake
        if m_wake_hr and 4 <= int(m_wake_hr.group(1)) <= 10 and not re.search(
            r"\b(pagi|siang|sore|malam|malem|morning|afternoon|evening|night|am|pm)\b", primary_wake, re.I
        ):
            wake_parse_text = f"{primary_wake} pagi"
        temp_w = resolve_temporal_expression(wake_parse_text, now=ref_now, tz=tz)
        ambig_w = _detect_ambiguous_hour(wake_parse_text)
        missing_w = "Jam berapa mau dibangunin?" if (temp_w.has_date and not temp_w.has_time) else None
        title_w = _clean_entity_title(primary_wake)
        if not title_w or title_w.lower() in ("bangunin gw", "bangunin", "wake me up", "wake up"):
            title_w = "Bangun"
        esc_policy = list(_DEFAULT_WAKE_UP_ESCALATION) if wants_phone_ring else [
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 3, "channel": "desktop", "require_ack": True},
            {"delay_min": 10, "channel": "telegram", "require_ack": False},
        ]
        time_conf = 0.45 if ambig_w else (0.25 if missing_w else (0.95 if temp_w.has_time else 0.7))
        overall_w = round((0.96 + time_conf) / 2, 2)
        if ambig_w:
            result["clarification_requests"].append({"field": "time", "clause_index": 0, "question": ambig_w})
        elif missing_w:
            result["clarification_requests"].append({"field": "time", "clause_index": 0, "question": missing_w})
        result["intents"] = ["CREATE_REMINDER"]
        result["tasks"].append(
            {
                "title": title_w,
                "due_at_ms": temp_w.due_at_ms,
                "reminder_at_ms": temp_w.reminder_at_ms,
                "has_date": temp_w.has_date,
                "has_time": temp_w.has_time,
                "category": "wake_up",
                "priority": "urgent",
                "confidence": overall_w,
            }
        )
        result["reminders"].append(
            {
                "target_title": title_w,
                "offset_minutes": 0,
                "scheduled_at_ms": temp_w.reminder_at_ms,
                "timezone": str(tz),
                "category": "wake_up",
                "reminder_type": "wake_up",
                "priority": "urgent",
                "allow_phone_call": wants_phone_ring,
                "ack_required": True,
                "escalation_policy": esc_policy,
                "rrule": temp_w.recurrence,
            }
        )
        result["action_plan"].append(
            {
                "action": "create_reminder",
                "title": title_w,
                "due_at_ms": temp_w.due_at_ms,
                "reminder_type": "wake_up",
                "allow_phone_call": wants_phone_ring,
            }
        )
        result["confidence_by_field"] = {"intent": 0.96, "time": time_conf, "overall": overall_w}
        result["overall_confidence"] = overall_w
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 6. Conditional automation ("Kalau sampai Jumat belum selesai, ingetin lagi" /
    #    "Kalau gw belum pulang jam 9, remind gw buat kabarin Ataa" /
    #    "Jam 5 sore besok, kalau belum selesai tugasnya, kasih notif lagi sejam kemudian")
    m_cond = _CONDITION_RE.search(normalized)
    if m_cond:
        lead_when = (m_cond.group("lead_when") or "").strip()
        when_core = (m_cond.group("when") or "").strip()
        when_tail = (m_cond.group("when_tail") or "").strip()
        when_raw = " ".join(part for part in (lead_when, when_core, when_tail) if part).strip()
        then_raw = (m_cond.group("then") or "ingetin lagi").strip()
        temp_cond = resolve_temporal_expression(when_raw, now=ref_now, tz=tz)
        action_type = "reschedule" if _RESCHEDULE_RE.search(then_raw) else "remind"
        followup_delay_min = 0
        if re.search(r"\b(sejam\s+kemudian|1\s+jam\s+kemudian|an?\s+hour\s+later|1\s+hour\s+later)\b", then_raw, re.I):
            followup_delay_min = 60
        else:
            m_delay = re.search(r"\b(\d{1,3})\s*(menit|mins?|minutes?|jam|hours?)\s*(?:kemudian|lagi|later)\b", then_raw, re.I)
            if m_delay:
                dv = int(m_delay.group(1))
                followup_delay_min = dv * 60 if m_delay.group(2).lower().startswith(("jam", "hour")) else dv
        eval_ms = temp_cond.due_at_ms
        if eval_ms and followup_delay_min > 0:
            eval_ms = eval_ms + followup_delay_min * 60_000
        result["intents"] = ["CREATE_CONDITION"]
        result["conditions"].append(
            {
                "trigger_type": "deadline_incomplete",
                "when_text": when_raw,
                "evaluate_at_ms": eval_ms,
                "base_at_ms": temp_cond.due_at_ms,
                "followup_delay_min": followup_delay_min,
                "then_text": then_raw,
                "action_type": action_type,
                "confidence": 0.9 if (temp_cond.has_date or temp_cond.has_time) else 0.65,
            }
        )
        result["action_plan"].append({"action": "create_condition", "action_type": action_type})
        result["confidence_by_field"] = {"intent": 0.92, "date": 0.9 if (temp_cond.has_date or temp_cond.has_time) else 0.5}
        result["overall_confidence"] = 0.91 if (temp_cond.has_date or temp_cond.has_time) else 0.71
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 6b. Weather-conditional reminder ("Kalau hujan, ingetin gw bawa payung.")
    m_weather = _WEATHER_CONDITION_RE.search(normalized)
    if m_weather:
        then_raw = (m_weather.group("then") or "").strip()
        if not then_raw:
            then_raw = _WEATHER_CONDITION_RE.sub("", normalized).strip(" ,.!?")
        temp_wx = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
        eval_ms = temp_wx.due_at_ms if (temp_wx.has_date or temp_wx.has_time) else None
        result["intents"] = ["CREATE_CONDITION"]
        result["conditions"].append(
            {
                "trigger_type": "weather_rain",
                "when_text": m_weather.group(0).strip(),
                "evaluate_at_ms": eval_ms,
                "base_at_ms": eval_ms,
                "followup_delay_min": 0,
                "then_text": then_raw or normalized,
                "action_type": "remind",
                "confidence": 0.9 if eval_ms else 0.72,
            }
        )
        result["action_plan"].append({"action": "create_condition", "action_type": "remind", "trigger_type": "weather_rain"})
        result["confidence_by_field"] = {"intent": 0.92, "time": 0.9 if eval_ms else 0.45}
        result["overall_confidence"] = 0.91 if eval_ms else 0.69
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket)
        return result

    # 7. Calendar availability query ("Gw punya waktu kosong dua jam besok?")
    if _AVAILABILITY_RE.search(normalized):
        temp_av = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
        m_hrs = re.search(r"(\d+|satu|dua|tiga|one|two|three)\s*(?:jam|hour)", normalized, re.I)
        word_hrs = {"satu": 1, "one": 1, "dua": 2, "two": 2, "tiga": 3, "three": 3}
        duration_min = 60
        if m_hrs:
            tok = m_hrs.group(1).lower()
            duration_min = (word_hrs.get(tok) or int(tok)) * 60
        result["intents"] = ["CHECK_AVAILABILITY"]
        result["action_plan"].append(
            {
                "action": "check_availability",
                "target_date": temp_av.local_iso[:10] if temp_av.local_iso else ref_day,
                "duration_min": duration_min,
            }
        )
        result["confidence_by_field"] = {"intent": 0.94, "date": 0.9 if temp_av.has_date else 0.7}
        result["overall_confidence"] = 0.92
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 8. Task breakdown ("Bagi pekerjaan skripsi ini jadi beberapa bagian")
    if _BREAKDOWN_RE.search(normalized):
        result["intents"] = ["BREAKDOWN_TASK"]
        result["action_plan"].append({"action": "breakdown_task", "raw": normalized})
        result["confidence_by_field"] = {"intent": 0.93}
        result["overall_confidence"] = 0.93
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 9. List / Query tasks ("Apa aja yang belum gw kerjain minggu ini?")
    if _LIST_TASKS_RE.search(normalized):
        result["intents"] = ["LIST_TASKS"]
        result["action_plan"].append({"action": "list_tasks"})
        result["confidence_by_field"] = {"intent": 0.94}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 10. Context reference reschedule ("Yang tadi geser ke jam 10")
    if _RESCHEDULE_RE.search(normalized) and re.search(r"\b(yang\s+tadi|itu|sebelumnya|that\s+one|that\s+task)\b", normalized, re.I):
        temp_rs = resolve_temporal_expression(normalized, now=ref_now, tz=tz)
        ambig_q = _detect_ambiguous_hour(normalized)
        result["intents"] = ["RESCHEDULE_TASK"]
        result["entity_references"].append({"kind": "previous_task", "raw": normalized})
        result["action_plan"].append({"action": "reschedule_previous", "due_at_ms": temp_rs.due_at_ms})
        time_conf = 0.45 if ambig_q else (0.92 if temp_rs.has_time else 0.6)
        result["confidence_by_field"] = {"intent": 0.93, "time": time_conf}
        result["overall_confidence"] = round((0.93 + time_conf) / 2, 2)
        if ambig_q:
            result["clarification_requests"].append({"field": "time", "question": ambig_q})
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 11. Multi-intent Clause Segmentation (Tasks, Events, Offset Reminders, Recurring Tasks)
    clauses = segment_clauses(normalized)
    inherited_date_prefix: str | None = None
    inherited_period: str | None = None
    last_parent_ref: dict[str, Any] | None = None
    conf_scores: list[float] = []

    for idx, clause in enumerate(clauses):
        # Check if this clause is purely an offset reminder attached to the previous event/task
        m_off = _REMINDER_OFFSET_ONLY_RE.match(clause)
        if m_off and last_parent_ref is not None:
            if m_off.group(1):
                num = int(m_off.group(1))
                unit = (m_off.group(2) or "menit").lower()
                offset_min = num * 60 if unit in ("jam", "hour") else num
            elif "seperempat" in clause.lower():
                offset_min = 15
            else:
                offset_min = 30
            parent_due = last_parent_ref.get("start_at_ms") or last_parent_ref.get("due_at_ms")
            rem_ms = (parent_due - offset_min * 60_000) if parent_due else None
            result["reminders"].append(
                {
                    "target_title": last_parent_ref["title"],
                    "offset_minutes": offset_min,
                    "scheduled_at_ms": rem_ms,
                    "timezone": str(tz),
                }
            )
            if "CREATE_REMINDER" not in result["intents"]:
                result["intents"].append("CREATE_REMINDER")
            result["action_plan"].append(
                {"action": "create_reminder", "target_title": last_parent_ref["title"], "offset_minutes": offset_min}
            )
            conf_scores.append(0.95)
            continue

        # Check if this clause is purely a bare reminder clock for the previous event/task ("ingetin jam 8 pagi")
        if _REMINDER_CLOCK_ONLY_RE.match(clause) and last_parent_ref is not None:
            rem_clause = f"{inherited_date_prefix} {clause}" if inherited_date_prefix else clause
            rem_temp = resolve_temporal_expression(rem_clause, now=ref_now, tz=tz)
            if rem_temp.due_at_ms:
                if "start_at_ms" in last_parent_ref:
                    last_parent_ref["start_at_ms"] = rem_temp.due_at_ms
                else:
                    last_parent_ref["due_at_ms"] = rem_temp.due_at_ms
                last_parent_ref["has_time"] = True
            result["reminders"].append(
                {
                    "target_title": last_parent_ref["title"],
                    "offset_minutes": 0,
                    "scheduled_at_ms": rem_temp.due_at_ms,
                    "timezone": str(tz),
                }
            )
            if "CREATE_REMINDER" not in result["intents"]:
                result["intents"].append("CREATE_REMINDER")
            conf_scores.append(0.95)
            continue

        # Inherit date anchor ("besok", "Senin", etc.) and period ("pagi") from an earlier clause if this clause only gives a time
        date_m = _DATE_CONTEXT_RE.search(clause)
        period_m = re.search(r"\b(pagi|siang|sore|malam|malem|morning|afternoon|evening|night)\b", clause, re.I)
        effective_clause = clause
        if date_m:
            inherited_date_prefix = date_m.group(1)
        elif inherited_date_prefix and re.search(r"\b(?:jam|pukul|at)\s+\d{1,2}\b", clause, re.I):
            effective_clause = f"{inherited_date_prefix} {effective_clause}"
        if period_m:
            inherited_period = period_m.group(1)
        elif inherited_period and re.search(r"\b(?:jam|pukul|at)\s+\d{1,2}\b", clause, re.I):
            effective_clause = f"{effective_clause} {inherited_period}"

        temp = resolve_temporal_expression(effective_clause, now=ref_now, tz=tz)
        rec = temp.recurrence
        title_strict = _clean_entity_title(clause, allow_fallback=False)
        title = title_strict if rec else _clean_entity_title(clause, allow_fallback=True)
        ambig_q = _detect_ambiguous_hour(effective_clause)
        is_reminder_req = bool(re.search(r"\b(ingetin|ingatkan|remind|reminder|jangan\s+lupa)\b", clause, re.I))
        is_event_req = bool(_EVENT_CUE_RE.search(clause))

        # Flag missing clock time on explicit reminder requests ("Ingetin gw bayar listrik besok")
        missing_time_q: str | None = None
        if is_reminder_req and temp.has_date and not temp.has_time and not rec:
            missing_time_q = "Jam berapa pengingatnya?"
        missing_title_q: str | None = None
        if rec and not title_strict:
            missing_title_q = "Reminder rutin ini untuk kegiatan apa?"

        time_conf = 0.45 if ambig_q else (0.25 if missing_time_q else (0.94 if temp.has_time else 0.7))
        date_conf = 0.94 if (temp.has_date or rec) else 0.65
        clause_conf = round((0.92 + time_conf + date_conf) / 3, 2)
        if missing_title_q:
            clause_conf = min(clause_conf, 0.55)
        conf_scores.append(clause_conf)

        if ambig_q:
            result["clarification_requests"].append({"field": "time", "clause_index": idx, "question": ambig_q})
        elif missing_time_q:
            result["clarification_requests"].append({"field": "time", "clause_index": idx, "question": missing_time_q})
        if missing_title_q:
            result["clarification_requests"].append({"field": "title", "clause_index": idx, "question": missing_title_q})

        if rec:
            item = {
                "title": title,
                "due_at_ms": temp.due_at_ms,
                "recurrence": rec,
                "has_time": temp.has_time,
                "confidence": clause_conf,
            }
            result["tasks"].append(item)
            result["recurrence_rules"].append({"target_title": title, "rule": rec, "timezone": str(tz)})
            if "CREATE_RECURRING_TASK" not in result["intents"]:
                result["intents"].append("CREATE_RECURRING_TASK")
            result["action_plan"].append({"action": "create_recurring_task", "title": title, "rule": rec})
            last_parent_ref = item
        elif is_event_req:
            ev = {
                "title": title,
                "start_at_ms": temp.due_at_ms,
                "duration_min": 60,
                "has_time": temp.has_time,
                "confidence": clause_conf,
            }
            result["events"].append(ev)
            if "CREATE_EVENT" not in result["intents"]:
                result["intents"].append("CREATE_EVENT")
            result["action_plan"].append({"action": "create_event", "title": title, "start_at_ms": temp.due_at_ms})
            last_parent_ref = ev
            # If the same clause also carries inline reminder offset(s) ("ingetin 30 menit sebelumnya", "H-1 dan 30 menit sebelumnya")
            offsets_to_emit = temp.reminder_offsets_min or ([temp.reminder_offset_min] if temp.reminder_offset_min else [])
            for off_min in offsets_to_emit:
                rem_ms = (temp.due_at_ms - off_min * 60_000) if temp.due_at_ms else None
                result["reminders"].append(
                    {
                        "target_title": title,
                        "offset_minutes": off_min,
                        "scheduled_at_ms": rem_ms,
                        "timezone": str(tz),
                    }
                )
                if "CREATE_REMINDER" not in result["intents"]:
                    result["intents"].append("CREATE_REMINDER")
        elif is_reminder_req or temp.has_date or temp.has_time:
            task_item = {
                "title": title,
                "due_at_ms": temp.due_at_ms,
                "reminder_at_ms": temp.reminder_at_ms,
                "has_date": temp.has_date,
                "has_time": temp.has_time,
                "confidence": clause_conf,
            }
            result["tasks"].append(task_item)
            intent_name = "CREATE_REMINDER" if is_reminder_req else "CREATE_TASK"
            if intent_name not in result["intents"]:
                result["intents"].append(intent_name)
            result["action_plan"].append({"action": intent_name.lower(), "title": title, "due_at_ms": temp.due_at_ms})
            last_parent_ref = task_item
            if is_reminder_req and temp.reminder_at_ms:
                offsets_to_emit = temp.reminder_offsets_min or [0]
                for off_min in offsets_to_emit:
                    sched_ms = (temp.due_at_ms - off_min * 60_000) if (temp.due_at_ms and off_min > 0) else temp.reminder_at_ms
                    result["reminders"].append(
                        {
                            "target_title": title,
                            "offset_minutes": off_min,
                            "scheduled_at_ms": sched_ms,
                            "timezone": str(tz),
                            "allow_phone_call": wants_phone_ring,
                        }
                    )

    if not result["intents"]:
        result["intents"] = ["CONVERSATION"]
        result["confidence_by_field"] = {"intent": 0.6}
        result["overall_confidence"] = 0.6
    else:
        avg_conf = round(sum(conf_scores) / max(1, len(conf_scores)), 2)
        result["confidence_by_field"] = {
            "intent": 0.94,
            "time": 0.4 if result["clarification_requests"] else 0.92,
            "overall": avg_conf,
        }
        result["overall_confidence"] = avg_conf

    result["idempotency_key"] = _compute_idempotency_key(
        normalized, ref_day, result["intents"], ref_minute_bucket=ref_minute_bucket
    )
    return result


def validate_extraction(payload: dict[str, Any]) -> tuple[bool, list[str]]:
    """Deterministic schema validator for Phase 1 structured extraction payloads."""
    errors: list[str] = []
    if payload.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"Invalid schema_version: {payload.get('schema_version')}")
    intents = payload.get("intents")
    if not isinstance(intents, list) or not intents:
        errors.append("intents must be a non-empty list")
    else:
        for it in intents:
            if it not in VALID_INTENTS:
                errors.append(f"Unsupported intent enum: {it}")
    for key in ("tasks", "events", "notes", "ideas"):
        for item in payload.get(key) or []:
            if not str(item.get("title") or "").strip():
                errors.append(f"{key} item missing non-empty title")
    for tx in payload.get("transactions") or []:
        if not isinstance(tx.get("amount"), (int, float)) or float(tx["amount"]) <= 0:
            errors.append("transaction amount must be positive")
    overall = payload.get("overall_confidence")
    if not isinstance(overall, (int, float)) or not (0.0 <= float(overall) <= 1.0):
        errors.append("overall_confidence out of [0, 1]")
    return len(errors) == 0, errors


class _NullLock:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *args: Any) -> None:
        return None


class PendingClarificationManager:
    """
    Thread-scoped multi-turn slot-filling manager.
    Preserves pending intent across clarification turns so 'Sore aja' updates the
    pending task instead of creating a duplicate.
    Supports optional canonical SQLite persistence (`pos_pending_clarifications`) so
    pending drafts survive service restarts without cross-contaminating threads/users.
    """

    def __init__(
        self,
        ttl_seconds: int = 600,
        *,
        connect_fn: Any | None = None,
        lock: Any | None = None,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._connect = connect_fn
        self._lock = lock
        self._pending: dict[str, tuple[float, dict[str, Any]]] = {}
        if self._connect is not None:
            self._ensure_schema()

    def _ensure_schema(self) -> None:
        if self._connect is None:
            return
        ctx = self._lock if self._lock is not None else _NullLock()
        with ctx:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS pos_pending_clarifications (
                        scope_key TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        expires_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    )
                    """
                )
                conn.commit()
            finally:
                conn.close()

    def _key(self, thread_id: str | None, user_id: str = "owner") -> str:
        return f"{user_id}:{thread_id or 'default'}"

    def _owner_dm_key(self, user_id: str = "owner") -> str:
        return f"owner_dm:{user_id}"

    def _write_key(self, k: str, extraction: dict[str, Any]) -> None:
        now_ms = int(time.time() * 1000)
        exp_ms = now_ms + self.ttl_seconds * 1000
        self._pending[k] = (time.monotonic() + self.ttl_seconds, extraction)
        if self._connect is not None:
            ctx = self._lock if self._lock is not None else _NullLock()
            with ctx:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO pos_pending_clarifications (scope_key, payload_json, expires_at_ms, updated_at_ms)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(scope_key) DO UPDATE SET
                            payload_json = excluded.payload_json,
                            expires_at_ms = excluded.expires_at_ms,
                            updated_at_ms = excluded.updated_at_ms
                        """,
                        (k, json.dumps(extraction, ensure_ascii=False, default=str), exp_ms, now_ms),
                    )
                    conn.commit()
                finally:
                    conn.close()

    def _read_key(self, k: str) -> dict[str, Any] | None:
        entry = self._pending.get(k)
        if entry is not None:
            exp, payload = entry
            if time.monotonic() <= exp:
                return payload
            self._pending.pop(k, None)

        if self._connect is not None:
            now_ms = int(time.time() * 1000)
            ctx = self._lock if self._lock is not None else _NullLock()
            with ctx:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT payload_json, expires_at_ms FROM pos_pending_clarifications WHERE scope_key = ?",
                        (k,),
                    ).fetchone()
                    if not row:
                        return None
                    if int(row[1]) < now_ms:
                        conn.execute("DELETE FROM pos_pending_clarifications WHERE scope_key = ?", (k,))
                        conn.commit()
                        return None
                    payload = json.loads(row[0])
                    rem_sec = max(1.0, (int(row[1]) - now_ms) / 1000.0)
                    self._pending[k] = (time.monotonic() + rem_sec, payload)
                    return payload
                finally:
                    conn.close()
        return None

    def _delete_key(self, k: str) -> None:
        self._pending.pop(k, None)
        if self._connect is not None:
            ctx = self._lock if self._lock is not None else _NullLock()
            with ctx:
                conn = self._connect()
                try:
                    conn.execute("DELETE FROM pos_pending_clarifications WHERE scope_key = ?", (k,))
                    conn.commit()
                finally:
                    conn.close()

    def set_pending(
        self,
        thread_id: str | None,
        extraction: dict[str, Any],
        user_id: str = "owner",
        *,
        is_owner_dm: bool = False,
    ) -> None:
        self._write_key(self._key(thread_id, user_id), extraction)
        if is_owner_dm:
            self._write_key(self._owner_dm_key(user_id), extraction)

    def get_pending(
        self,
        thread_id: str | None,
        user_id: str = "owner",
        *,
        is_owner_dm: bool = False,
    ) -> dict[str, Any] | None:
        found = self._read_key(self._key(thread_id, user_id))
        if found is not None:
            return found
        if is_owner_dm:
            return self._read_key(self._owner_dm_key(user_id))
        return None

    def clear_pending(
        self,
        thread_id: str | None,
        user_id: str = "owner",
        *,
        is_owner_dm: bool = False,
    ) -> None:
        self._delete_key(self._key(thread_id, user_id))
        if is_owner_dm:
            self._delete_key(self._owner_dm_key(user_id))

    def apply_followup(
        self,
        thread_id: str | None,
        followup_text: str,
        *,
        now: datetime | None = None,
        tz: Any = DEFAULT_TZ,
        user_id: str = "owner",
        is_owner_dm: bool = False,
    ) -> dict[str, Any] | None:
        """
        Resolve a user's clarification reply (e.g. 'Sore aja', 'Jam 7 pagi', 'Batal')
        against the active pending extraction for this thread (or owner DM across channels).
        """
        pending = self.get_pending(thread_id, user_id, is_owner_dm=is_owner_dm)
        if not pending:
            return None

        clean = normalize_conversational_text(followup_text).strip(" .!?").lower()
        if re.fullmatch(r"(?:batal|cancel|gak\s+jadi|ga\s+jadi|nggak\s+jadi|jangan)", clean, re.I):
            self.clear_pending(thread_id, user_id, is_owner_dm=is_owner_dm)
            return {"status": "cancelled", "extraction": pending}

        # Resolve date and/or time from follow-up ("Sore aja", "Jam 7 pagi", "Besok jam 9 pagi", "25 Desember jam 10")
        ref_now = now or datetime.now(tz)
        temp_fu = resolve_temporal_expression(clean, now=ref_now, tz=tz)
        hour: int | None = None
        minute = 0
        resolved_date = None

        if temp_fu.has_date and temp_fu.due_at_ms:
            fu_dt = datetime.fromtimestamp(temp_fu.due_at_ms / 1000, tz=timezone.utc).astimezone(tz)
            resolved_date = fu_dt.date()
            if temp_fu.has_time:
                hour, minute = fu_dt.hour, fu_dt.minute

        if hour is None:
            m_explicit = re.search(
                r"(?:jam|pukul|at)?\s*(\d{1,2})(?:[:.](\d{2}))?\s*(pagi|siang|sore|malam|malem|am|pm)?",
                clean,
                re.I,
            )
            if m_explicit:
                h = int(m_explicit.group(1))
                minute = int(m_explicit.group(2) or 0)
                per = (m_explicit.group(3) or "").lower()
                if per in ("sore", "malam", "malem", "pm") and h < 12:
                    h += 12
                elif per in ("siang",) and 1 <= h <= 5:
                    h += 12
                elif per == "am" and h == 12:
                    h = 0
                if 0 <= h <= 23 and 0 <= minute <= 59:
                    hour = h
            else:
                # If pending text already had an ambiguous hour ("jam 7") and user answered "pagi"/"malam",
                # preserve that hour instead of overwriting with generic _SLOT_PERIOD_MAP!
                m_prev_hr = _AMBIGUOUS_HOUR_RE.search(str(pending.get("normalized_text") or ""))
                if m_prev_hr and re.search(r"\b(pagi|siang|sore|malam|malem|morning|afternoon|evening|night|am|pm)\b", clean, re.I):
                    h_prev = int(m_prev_hr.group(1))
                    if re.search(r"\b(sore|malam|malem|evening|night|pm)\b", clean, re.I) and h_prev < 12:
                        h_prev += 12
                    elif re.search(r"\b(siang|afternoon)\b", clean, re.I) and 1 <= h_prev <= 5:
                        h_prev += 12
                    hour, minute = h_prev, 0
                else:
                    for kw, (hh, mm) in _SLOT_PERIOD_MAP.items():
                        if re.search(rf"\b{kw}\b", clean):
                            hour, minute = hh, mm
                            break

        if hour is None and resolved_date is None:
            return None

        # Merge resolved date/time into the pending tasks/events/reminders/action_plan without creating duplicates!
        updated = json.loads(json.dumps(pending))
        resolved_ms_final: int | None = None
        for bucket in ("tasks", "events"):
            for item in updated.get(bucket) or []:
                base_ms = item.get("due_at_ms") or item.get("start_at_ms")
                if base_ms:
                    dt = datetime.fromtimestamp(base_ms / 1000, tz=timezone.utc).astimezone(tz)
                else:
                    dt = ref_now + timedelta(days=1)
                if resolved_date is not None:
                    dt = dt.replace(year=resolved_date.year, month=resolved_date.month, day=resolved_date.day)
                if hour is not None:
                    dt = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    item["has_time"] = True
                new_ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                resolved_ms_final = new_ms
                if bucket == "tasks":
                    item["due_at_ms"] = new_ms
                    item["reminder_at_ms"] = new_ms
                else:
                    item["start_at_ms"] = new_ms
                item["confidence"] = 0.96

        # Also update action_plan entries for RESCHEDULE_TASK / RESCHEDULE_REMINDER
        for ap_item in updated.get("action_plan") or []:
            if ap_item.get("action") in ("reschedule_previous", "reschedule_reminder"):
                base_ms = ap_item.get("due_at_ms")
                dt = (
                    datetime.fromtimestamp(int(base_ms) / 1000, tz=timezone.utc).astimezone(tz)
                    if base_ms
                    else ref_now
                )
                if resolved_date is not None:
                    dt = dt.replace(year=resolved_date.year, month=resolved_date.month, day=resolved_date.day)
                if hour is not None:
                    dt = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    if resolved_date is None and dt <= ref_now:
                        dt = dt + timedelta(days=1)
                new_ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                ap_item["due_at_ms"] = new_ms
                ap_item["has_date"] = resolved_date is not None
                ap_item["has_time"] = hour is not None
                resolved_ms_final = new_ms

        for rem_item in updated.get("reminders") or []:
            if resolved_ms_final is not None:
                off_m = int(rem_item.get("offset_minutes") or 0)
                rem_item["scheduled_at_ms"] = resolved_ms_final - off_m * 60_000
        if not updated.get("reminders") and resolved_ms_final is not None and updated.get("tasks"):
            t0 = updated["tasks"][0]
            updated["reminders"] = [
                {
                    "target_title": t0.get("title") or "Reminder",
                    "offset_minutes": 0,
                    "scheduled_at_ms": resolved_ms_final,
                    "timezone": str(tz),
                }
            ]

        updated["clarification_requests"] = []
        updated["confidence_by_field"]["time"] = 0.96
        updated["overall_confidence"] = 0.95
        self.clear_pending(thread_id, user_id, is_owner_dm=is_owner_dm)
        return {"status": "resolved", "extraction": updated}
