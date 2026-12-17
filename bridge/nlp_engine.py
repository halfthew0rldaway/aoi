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
    r"\b(?:kalau|kalo|jika|if)\s+(?:sampai\s+|sampe\s+|by\s+)?(?P<when>[^,]+?)\s+(?:belum\s+(?:selesai|kelar|done|ada\s+balasan)|not\s+(?:done|finished))(?:\s*,?\s*(?P<then>.+))?$",
    re.I,
)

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
    # Do not split conditional sentences on their internal comma
    if _CONDITION_RE.search(normalized_text):
        return [normalized_text]
    # Do not split pure multi-item finance statements (handled by _extract_transactions)
    if _extract_transactions(normalized_text):
        return [normalized_text]
    # Do not split idea/note capture sentences on their internal comma
    if _IDEA_RE.search(normalized_text) or _NOTE_RE.search(normalized_text):
        return [normalized_text]

    raw_parts = re.split(
        r"\s*(?:;\s*|,\s*(?:terus|lalu|kemudian|dan|and\s+then|and|then)\s+|\s+(?:terus|lalu|kemudian|and\s+then)\s+|,\s+(?=(?:ingetin|ingatkan|remind|jam\s+\d|tiap\s+|setiap\s+|every\s+|besok\b|senin\b|selasa\b|rabu\b|kamis\b|jumat\b|sabtu\b|minggu\b)))",
        normalized_text,
        flags=re.I,
    )
    parts = [p.strip(" ,.") for p in raw_parts if p and p.strip(" ,.")]
    return parts if parts else [normalized_text]


def _clean_entity_title(clause: str) -> str:
    """Extract a clean, concise human-readable title from a single clause."""
    t = clause.strip(" .!?")
    t = re.sub(
        r"^(?:(?:besok|lusa|hari\s+ini|nanti)\s+)?(?:(?:pagi|siang|sore|malam|malem)\s+)?",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"^(?:(?:tiap|setiap|every)\s+(?:hari|senin|selasa|rabu|kamis|jumat|jum'at|sabtu|minggu|monday|tuesday|wednesday|thursday|friday|saturday|sunday)(?:\s+(?:pagi|siang|sore|malam|malem))?\s+)",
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
        return clause.strip(" .!?")[:80]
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


def _compute_idempotency_key(normalized_text: str, ref_day: str, intents: list[str]) -> str:
    canonical = json.dumps(
        {"v": SCHEMA_VERSION, "day": ref_day, "intents": intents, "text": normalized_text.lower()},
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
    ref_day = ref_now.astimezone(tz).date().isoformat()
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
        result["idempotency_key"] = _compute_idempotency_key("", ref_day, result["intents"])
        return result

    # 1. Reminder mute ("Jangan ingetin gw soal itu lagi") -> mute reminder, NEVER delete task!
    if _MUTE_REMINDER_RE.search(normalized):
        result["intents"] = ["MUTE_REMINDER"]
        result["entity_references"].append({"kind": "reminder_ref", "raw": normalized})
        result["action_plan"].append({"action": "mute_reminder", "delete_task": False})
        result["confidence_by_field"] = {"intent": 0.95}
        result["overall_confidence"] = 0.95
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 2. Explicit negation -> hard NO_OP_NEGATED
    if _NEGATION_RE.search(normalized):
        result["intents"] = ["NO_OP_NEGATED"]
        result["confidence_by_field"] = {"intent": 0.98}
        result["overall_confidence"] = 0.98
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 3. Hypothetical -> hard NO_OP_HYPOTHETICAL
    if _HYPOTHETICAL_RE.search(normalized):
        result["intents"] = ["NO_OP_HYPOTHETICAL"]
        result["confidence_by_field"] = {"intent": 0.95}
        result["overall_confidence"] = 0.95
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 3b. Pure casual greeting / smalltalk (e.g. "Halo Friday, apa kabar hari ini?") -> CONVERSATION, zero mutations!
    if _CASUAL_GREETING_RE.search(normalized) and not re.search(
        r"\b(ingetin|ingatkan|remind|reminder|catet|catat|todo|task|kelas|meeting|jadwal|beli|bayar|tiap|setiap|every)\b",
        normalized,
        re.I,
    ):
        result["intents"] = ["CONVERSATION"]
        result["confidence_by_field"] = {"intent": 0.94}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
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
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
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
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 5. Financial transactions ("Gw tadi beli makan 35 ribu sama bensin 50 ribu")
    txs = _extract_transactions(normalized)
    if txs:
        result["intents"] = ["RECORD_TRANSACTION"]
        result["transactions"] = txs
        result["needs_confirmation"] = True  # Layer 17: financial capture requires explicit confirmation
        result["action_plan"].append(
            {"action": "record_transactions", "count": len(txs), "requires_confirmation": True}
        )
        result["confidence_by_field"] = {"intent": 0.93, "amount": 0.95, "currency": 0.95}
        result["overall_confidence"] = 0.94
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
        return result

    # 6. Conditional automation ("Kalau sampai Jumat belum selesai, ingetin lagi")
    m_cond = _CONDITION_RE.search(normalized)
    if m_cond:
        when_raw = m_cond.group("when").strip()
        then_raw = (m_cond.group("then") or "ingetin lagi").strip()
        temp_cond = resolve_temporal_expression(when_raw, now=ref_now, tz=tz)
        action_type = "reschedule" if _RESCHEDULE_RE.search(then_raw) else "remind"
        result["intents"] = ["CREATE_CONDITION"]
        result["conditions"].append(
            {
                "trigger_type": "deadline_incomplete",
                "when_text": when_raw,
                "evaluate_at_ms": temp_cond.due_at_ms,
                "then_text": then_raw,
                "action_type": action_type,
                "confidence": 0.9 if temp_cond.has_date else 0.65,
            }
        )
        result["action_plan"].append({"action": "create_condition", "action_type": action_type})
        result["confidence_by_field"] = {"intent": 0.92, "date": 0.9 if temp_cond.has_date else 0.5}
        result["overall_confidence"] = 0.91 if temp_cond.has_date else 0.71
        result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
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
            num = int(m_off.group(1)) if m_off.group(1) else 30
            unit = (m_off.group(2) or "menit").lower()
            offset_min = num * 60 if unit in ("jam", "hour") else num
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
        title = _clean_entity_title(clause)
        ambig_q = _detect_ambiguous_hour(effective_clause)
        is_reminder_req = bool(re.search(r"\b(ingetin|ingatkan|remind|reminder|jangan\s+lupa)\b", clause, re.I))
        is_event_req = bool(_EVENT_CUE_RE.search(clause))

        # Flag missing clock time on explicit reminder requests ("Ingetin gw bayar listrik besok")
        missing_time_q: str | None = None
        if is_reminder_req and temp.has_date and not temp.has_time and not rec:
            missing_time_q = "Jam berapa pengingatnya?"

        time_conf = 0.45 if ambig_q else (0.25 if missing_time_q else (0.94 if temp.has_time else 0.7))
        date_conf = 0.94 if (temp.has_date or rec) else 0.65
        clause_conf = round((0.92 + time_conf + date_conf) / 3, 2)
        conf_scores.append(clause_conf)

        if ambig_q:
            result["clarification_requests"].append({"field": "time", "clause_index": idx, "question": ambig_q})
        elif missing_time_q:
            result["clarification_requests"].append({"field": "time", "clause_index": idx, "question": missing_time_q})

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
            # If the same clause also carries an inline reminder offset ("ingetin 30 menit sebelumnya")
            if temp.reminder_offset_min:
                rem_ms = (temp.due_at_ms - temp.reminder_offset_min * 60_000) if temp.due_at_ms else None
                result["reminders"].append(
                    {
                        "target_title": title,
                        "offset_minutes": temp.reminder_offset_min,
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
                result["reminders"].append(
                    {
                        "target_title": title,
                        "offset_minutes": temp.reminder_offset_min or 0,
                        "scheduled_at_ms": temp.reminder_at_ms,
                        "timezone": str(tz),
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

    result["idempotency_key"] = _compute_idempotency_key(normalized, ref_day, result["intents"])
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

        # Resolve time from either a period word ("sore aja", "pagi") or explicit clock ("jam 7 pagi", "19:30")
        hour: int | None = None
        minute = 0
        m_explicit = re.search(r"(?:jam|pukul|at)?\s*(\d{1,2})(?:[:.](\d{2}))?\s*(pagi|siang|sore|malam|malem|am|pm)?", clean, re.I)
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
            for kw, (hh, mm) in _SLOT_PERIOD_MAP.items():
                if re.search(rf"\b{kw}\b", clean):
                    hour, minute = hh, mm
                    break

        if hour is None:
            return None

        # Merge resolved hour/minute into the pending tasks/events without creating duplicates!
        ref_now = now or datetime.now(tz)
        updated = json.loads(json.dumps(pending))
        for bucket in ("tasks", "events"):
            for item in updated.get(bucket) or []:
                base_ms = item.get("due_at_ms") or item.get("start_at_ms")
                if base_ms:
                    dt = datetime.fromtimestamp(base_ms / 1000, tz=timezone.utc).astimezone(tz)
                else:
                    dt = ref_now + timedelta(days=1)
                dt = dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
                new_ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                if bucket == "tasks":
                    item["due_at_ms"] = new_ms
                    item["reminder_at_ms"] = new_ms
                else:
                    item["start_at_ms"] = new_ms
                item["has_time"] = True
                item["confidence"] = 0.96

        updated["clarification_requests"] = []
        updated["confidence_by_field"]["time"] = 0.96
        updated["overall_confidence"] = 0.95
        self.clear_pending(thread_id, user_id, is_owner_dm=is_owner_dm)
        return {"status": "resolved", "extraction": updated}
