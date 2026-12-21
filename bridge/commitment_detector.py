"""
Phase N4a — Conversational Commitment Detector & Staged Reminder Inbox (`commitment_detector.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Distinguishes 6 conversational classes cleanly:
1. `explicit_reminder`      ("Besok jam 7 ingetin gw...", "Remind me to...")
2. `task`                   ("Nanti malam gw harus revisi laporan", "Jumat jangan lupa bayar tagihan")
3. `tentative_intention`    ("Kayaknya minggu depan gw mau servis laptop")
4. `idea`                   ("Kepikiran bikin fitur auto-backup PocketDock")
5. `conditional_commitment` ("Kalau udah selesai sempro, ingetin gw update CV")
6. `hypothetical`           ("Kalau misalnya gw batalin semua jadwal gimana?")
   (+ `casual_conversation` for normal non-commitment chatter)

Core Guarantees:
- NEVER silently creates an active reminder from casual chat, tentative intentions,
  ideas, or hypotheticals.
- Stages meaningful commitments above confidence threshold (>= 0.72) into `pos_commitment_inbox`
  (and optionally mirrors into `PersonalOSEngine.open_loops` with `source_conversation_id`)
  for natural 1-click user confirmation (`promote_to_reminder`, `promote_to_task`, `dismiss`).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from task_intelligence import DEFAULT_TZ, resolve_temporal_expression

COMMITMENT_CLASSES = frozenset(
    {
        "explicit_reminder",
        "task",
        "tentative_intention",
        "idea",
        "conditional_commitment",
        "hypothetical",
        "casual_conversation",
    }
)

_HYPOTHETICAL_RE = re.compile(
    r"\b(kalau\s+misalnya|kalo\s+misalnya|misalnya\s+gw|seandainya|what\s+if|suppose\s+i|imagine\s+if|andaikan)\b",
    re.I,
)
_NEGATED_CMD_RE = re.compile(
    r"^\s*(?:jangan|gak\s+usah|ga\s+usah|tidak\s+perlu|don'?t|do\s+not|stop)\s+"
    r"(?:buat|bikin|hapus|delete|ingetin|remind|jadwalkan|schedule)\b",
    re.I,
)
_CONDITIONAL_MILESTONE_RE = re.compile(
    r"\b(?:kalau|kalo|jika|setelah|habis|abis|once|after|when)\s+"
    r"(?:udah|sudah|selesai|kelar|beres|done\s+with|finished)\s+([^,.;!?]{3,80})[,;]?\s+"
    r"(?:ingetin|ingatkan|remind(?:\s+me)?|gw\s+mau|gw\s+harus|tolong|please)\b(.+)",
    re.I,
)
_EXPLICIT_REMINDER_RE = re.compile(
    r"\b(ingetin|ingatkan|remind\s+me|set\s+(?:a\s+)?reminder|bangunin|wake\s+me\s+up|kasih\s+notif)\b",
    re.I,
)
_TENTATIVE_RE = re.compile(
    r"\b(kayaknya|kayanya|kyknya|mungkin|rencananya|niatnya|pengen(?:nya)?|kepingin|"
    r"maybe\s+i(?:'ll|\s+will|\s+should)|i\s+might|thinking\s+of|probably\s+gonna|plan\s+to)\b",
    re.I,
)
_IDEA_RE = re.compile(
    r"(?:\bide\s*:|\bidea\s*:|\b(?:punya\s+ide|kepikiran|catet\s+ide|catat\s+ide|save\s+idea|brainstorm)\b)",
    re.I,
)
_TASK_COMMITMENT_RE = re.compile(
    r"\b(gw\s+harus|gua\s+harus|aku\s+harus|saya\s+harus|harus\s+(?:revisi|bayar|kirim|kerjain|submit|belajar|selesain|bikin|cek|periksa|upload)|"
    r"jangan\s+lupa\s+(?:bayar|kirim|bawa|kerjain|revisi|cek|daftar|submit)|"
    r"i\s+(?:need\s+to|have\s+to|must|should\s+not\s+forget\s+to)|don'?t\s+forget\s+to)\b",
    re.I,
)
_QUESTION_ONLY_RE = re.compile(
    r"^\s*(?:apa|siapa|kenapa|mengapa|bagaimana|gimana|berapa|dimana|kapan|what|why|how|who|where|when|is|are|can|could|halo|hai|hi|hello|makasih|thanks)\b.*\?\s*$",
    re.I,
)


def _clean_commitment_title(raw: str) -> str:
    t = (raw or "").strip(" .!?\"'")
    t = re.sub(
        r"^(?:nanti\s+malam|besok|lusa|jumat|senin|selasa|rabu|kamis|sabtu|minggu|minggu\s+depan|bulan\s+depan|"
        r"kayaknya|kayanya|mungkin|rencananya|tolong|please)\s+",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"^(?:gw|gua|aku|saya|i)\s+(?:harus|mau|ingin|pengen|need\s+to|have\s+to|must|might|want\s+to)\s+",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(
        r"^(?:jangan\s+lupa|don'?t\s+forget\s+to|ingetin\s+gw(?:\s+buat|\s+untuk)?|remind\s+me\s+to)\s+",
        "",
        t,
        flags=re.I,
    )
    t = re.sub(r"\s+", " ", t).strip(" ,.-")
    if not t:
        t = (raw or "").strip()[:80]
    return (t[0].upper() + t[1:])[:140]


def classify_utterance(
    text: str,
    *,
    now: datetime | None = None,
    tz: Any = DEFAULT_TZ,
) -> dict[str, Any]:
    """
    Classify a conversational utterance into the 6-class commitment taxonomy + casual_conversation.
    Deterministic (<2ms), zero LLM calls, strictly guarded against false positives.
    """
    raw = " ".join((text or "").strip().split())
    if not raw or len(raw) < 4:
        return {
            "classification": "casual_conversation",
            "confidence": 0.99,
            "should_stage": False,
            "title": "",
            "trigger_condition": None,
            "suggested_at_ms": None,
            "rationale": "empty_or_too_short",
        }

    ref_now = (now or datetime.now(tz)).astimezone(tz) if isinstance(tz, ZoneInfo) else (now or datetime.now(DEFAULT_TZ))

    # 1. Hypothetical / negated command / pure question -> NEVER stage or create reminder
    if _HYPOTHETICAL_RE.search(raw):
        return {
            "classification": "hypothetical",
            "confidence": 0.96,
            "should_stage": False,
            "title": "",
            "trigger_condition": None,
            "suggested_at_ms": None,
            "rationale": "hypothetical_marker",
        }
    if _NEGATED_CMD_RE.search(raw):
        return {
            "classification": "casual_conversation",
            "confidence": 0.95,
            "should_stage": False,
            "title": "",
            "trigger_condition": None,
            "suggested_at_ms": None,
            "rationale": "negated_imperative",
        }
    if _QUESTION_ONLY_RE.match(raw) and not _EXPLICIT_REMINDER_RE.search(raw):
        return {
            "classification": "casual_conversation",
            "confidence": 0.94,
            "should_stage": False,
            "title": "",
            "trigger_condition": None,
            "suggested_at_ms": None,
            "rationale": "interrogative_query",
        }

    # 2. Milestone / event-conditional commitment ("Kalau udah selesai sempro, ingetin gw update CV.")
    m_cond = _CONDITIONAL_MILESTONE_RE.search(raw)
    if m_cond:
        milestone = m_cond.group(1).strip(" ,.")
        action_part = _clean_commitment_title(m_cond.group(2))
        return {
            "classification": "conditional_commitment",
            "confidence": 0.91,
            "should_stage": True,
            "title": action_part,
            "trigger_condition": f"After completing: {milestone}",
            "suggested_at_ms": None,
            "confirmation_prompt": f"Gw catet ke Inbox ya: setelah selesai '{milestone}', mau gw ingetin '{action_part}'?",
            "rationale": "milestone_conditional_pattern",
        }

    temp = resolve_temporal_expression(raw, now=ref_now, tz=tz)
    suggested_ms = int(temp.due_at_ms) if temp.due_at_ms else None

    # 3. Idea capture
    if _IDEA_RE.search(raw):
        cleaned = re.sub(r"^.*?(?:ide\s*:|punya\s+ide(?:\s+buat)?|kepikiran|catet\s+ide|catat\s+ide|save\s+idea|idea\s*:)\s*", "", raw, flags=re.I)
        title = _clean_commitment_title(cleaned or raw)
        return {
            "classification": "idea",
            "confidence": 0.89,
            "should_stage": True,
            "title": title,
            "trigger_condition": None,
            "suggested_at_ms": None,
            "confirmation_prompt": f"Simpan '{title}' sebagai ide di Second Brain / Inbox?",
            "rationale": "idea_marker",
        }

    # 4. Tentative intention ("Kayaknya minggu depan gw mau servis laptop.")
    if _TENTATIVE_RE.search(raw):
        has_actionable = bool(
            re.search(
                r"\b(mau|ingin|pengen|akan|servis|beli|pergi|kerja|belajar|rapihin|beresin|upgrade|daftar|service|fix|buy|clean|book|visit|update)\b",
                raw,
                re.I,
            )
        )
        conf = 0.84 if has_actionable else 0.62
        title = _clean_commitment_title(raw)
        return {
            "classification": "tentative_intention",
            "confidence": conf,
            "should_stage": conf >= 0.72,
            "title": title,
            "trigger_condition": None,
            "suggested_at_ms": suggested_ms,
            "confirmation_prompt": f"Kedengarannya masih rencana: '{title}'. Mau gw simpan ke Inbox dulu sebelum dijadwalkan?",
            "rationale": "tentative_intention_marker",
        }

    # 5. Explicit reminder request
    if _EXPLICIT_REMINDER_RE.search(raw):
        title = _clean_commitment_title(raw)
        return {
            "classification": "explicit_reminder",
            "confidence": 0.93,
            "should_stage": False,  # Handled directly by ReminderNLPService, not passive staging
            "title": title,
            "trigger_condition": None,
            "suggested_at_ms": suggested_ms,
            "rationale": "explicit_reminder_imperative",
        }

    # 6. Implicit task / obligation commitment ("Nanti malam gw harus revisi laporan", "Jumat jangan lupa bayar tagihan")
    if _TASK_COMMITMENT_RE.search(raw):
        title = _clean_commitment_title(raw)
        conf = 0.88 if (suggested_ms or temp.has_date or temp.has_time) else 0.78
        return {
            "classification": "task",
            "confidence": conf,
            "should_stage": conf >= 0.72,
            "title": title,
            "trigger_condition": None,
            "suggested_at_ms": suggested_ms,
            "confirmation_prompt": f"Gw tangkep komitmen: '{title}'. Mau gw jadikan reminder atau task?",
            "rationale": "obligation_commitment_marker",
        }

    return {
        "classification": "casual_conversation",
        "confidence": 0.92,
        "should_stage": False,
        "title": "",
        "trigger_condition": None,
        "suggested_at_ms": None,
        "rationale": "no_commitment_signal",
    }


class CommitmentInboxService:
    """Persists and manages staged conversational commitments in canonical `ops_state.db`."""

    STAGE_CONFIDENCE_THRESHOLD = 0.72

    def __init__(
        self,
        *,
        reminder_service: Any,
        connect_fn: Callable[[], sqlite3.Connection] | None = None,
        lock: threading.RLock | None = None,
        personal_os: Any | None = None,
        auto_init: bool = True,
    ) -> None:
        self.reminder_service = reminder_service
        self._connect = connect_fn or reminder_service._connect
        self._lock = lock or reminder_service._lock
        self.personal_os = personal_os
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_commitment_inbox (
                        id TEXT PRIMARY KEY,
                        classification TEXT NOT NULL,
                        title TEXT NOT NULL,
                        raw_excerpt TEXT NOT NULL DEFAULT '',
                        trigger_condition TEXT,
                        suggested_at_ms INTEGER,
                        confidence REAL NOT NULL DEFAULT 0.0,
                        source_conversation_id TEXT,
                        source_interface TEXT NOT NULL DEFAULT 'chat',
                        status TEXT NOT NULL DEFAULT 'pending',
                        linked_reminder_id TEXT,
                        linked_open_loop_id TEXT,
                        confirmation_prompt TEXT NOT NULL DEFAULT '',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_commit_status ON pos_commitment_inbox(status, updated_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _row_to_item(self, row: Any) -> dict[str, Any]:
        return {
            "id": row[0],
            "classification": row[1],
            "title": row[2],
            "raw_excerpt": row[3],
            "trigger_condition": row[4],
            "suggested_at_ms": int(row[5]) if row[5] is not None else None,
            "confidence": float(row[6]),
            "source_conversation_id": row[7],
            "source_interface": row[8],
            "status": row[9],
            "linked_reminder_id": row[10],
            "linked_open_loop_id": row[11],
            "confirmation_prompt": row[12],
            "created_at_ms": int(row[13]),
            "updated_at_ms": int(row[14]),
        }

    def detect_and_stage(
        self,
        text: str,
        *,
        conversation_id: str | None = None,
        source_interface: str = "chat",
        now: datetime | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Classify a chat message and stage high-confidence commitments without creating intrusive reminders."""
        self.ensure_schema()
        res = classify_utterance(text, now=now)
        if not res["should_stage"] or float(res["confidence"]) < self.STAGE_CONFIDENCE_THRESHOLD:
            return {"ok": True, "staged": False, "detection": res, "item": None}

        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        title = res["title"]

        # Deduplicate against existing pending item with same normalized title
        with self._lock:
            conn = self._connect()
            try:
                dup = conn.execute(
                    "SELECT id FROM pos_commitment_inbox WHERE status = 'pending' AND LOWER(title) = LOWER(?)",
                    (title,),
                ).fetchone()
                if dup:
                    row = conn.execute(
                        "SELECT id, classification, title, raw_excerpt, trigger_condition, suggested_at_ms, "
                        "confidence, source_conversation_id, source_interface, status, linked_reminder_id, "
                        "linked_open_loop_id, confirmation_prompt, created_at_ms, updated_at_ms "
                        "FROM pos_commitment_inbox WHERE id = ?",
                        (dup[0],),
                    ).fetchone()
                    return {"ok": True, "staged": False, "deduplicated": True, "detection": res, "item": self._row_to_item(row)}

                cid = f"cmit-{uuid.uuid4().hex[:10]}"
                loop_id: str | None = None
                if self.personal_os is not None and hasattr(self.personal_os, "upsert_open_loop"):
                    try:
                        loop = self.personal_os.upsert_open_loop(
                            title=title,
                            loop_type=res["classification"],
                            conversation_id=str(conversation_id or ""),
                            follow_up_condition=str(res.get("trigger_condition") or ""),
                        )
                        loop_id = str(loop.get("id") or "")
                    except Exception:
                        loop_id = None

                conn.execute(
                    """
                    INSERT INTO pos_commitment_inbox
                    (id, classification, title, raw_excerpt, trigger_condition, suggested_at_ms,
                     confidence, source_conversation_id, source_interface, status,
                     linked_reminder_id, linked_open_loop_id, confirmation_prompt, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        res["classification"],
                        title,
                        (text or "").strip()[:280],
                        res.get("trigger_condition"),
                        res.get("suggested_at_ms"),
                        float(res["confidence"]),
                        conversation_id,
                        source_interface[:32],
                        loop_id,
                        res.get("confirmation_prompt") or "",
                        ts,
                        ts,
                    ),
                )
                row = conn.execute(
                    "SELECT id, classification, title, raw_excerpt, trigger_condition, suggested_at_ms, "
                    "confidence, source_conversation_id, source_interface, status, linked_reminder_id, "
                    "linked_open_loop_id, confirmation_prompt, created_at_ms, updated_at_ms "
                    "FROM pos_commitment_inbox WHERE id = ?",
                    (cid,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "staged": True, "deduplicated": False, "detection": res, "item": self._row_to_item(row)}

    def list_inbox(self, *, status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
        self.ensure_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"""
                    SELECT id, classification, title, raw_excerpt, trigger_condition, suggested_at_ms,
                           confidence, source_conversation_id, source_interface, status,
                           linked_reminder_id, linked_open_loop_id, confirmation_prompt, created_at_ms, updated_at_ms
                    FROM pos_commitment_inbox {where}
                    ORDER BY created_at_ms DESC LIMIT ?
                    """,
                    params,
                ).fetchall()
            finally:
                conn.close()
        return [self._row_to_item(r) for r in rows]

    def promote_item(
        self,
        item_id: str,
        *,
        target: str = "reminder",
        scheduled_at_ms: int | None = None,
        title_override: str | None = None,
        category: str = "personal",
        priority: str = "normal",
        source_interface: str = "web",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Explicitly confirm and promote a staged commitment into a canonical reminder or intention."""
        self.ensure_schema()
        tgt = (target or "reminder").strip().lower()
        if tgt not in ("reminder", "intention", "dismiss"):
            raise ValueError(f"Unsupported promotion target: {target}")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, classification, title, raw_excerpt, trigger_condition, suggested_at_ms, "
                    "confidence, source_conversation_id, source_interface, status, linked_reminder_id, "
                    "linked_open_loop_id, confirmation_prompt, created_at_ms, updated_at_ms "
                    "FROM pos_commitment_inbox WHERE id = ?",
                    (item_id,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            raise KeyError(f"Commitment inbox item '{item_id}' not found.")
        item = self._row_to_item(row)
        final_title = (title_override or "").strip() or item["title"]

        if tgt == "dismiss":
            return self.dismiss_item(item_id, now_ms=ts)

        linked_rem_id: str | None = None
        created_rem: dict[str, Any] | None = None
        if tgt == "reminder":
            sched = scheduled_at_ms if scheduled_at_ms is not None else item.get("suggested_at_ms")
            c_res = self.reminder_service.create_reminder(
                title=final_title,
                description=item.get("trigger_condition") or item.get("raw_excerpt") or "",
                scheduled_at_ms=sched,
                draft=(sched is None),
                category=category,
                priority=priority,
                reminder_type="conditional" if item["classification"] == "conditional_commitment" else "one_time",
                thread_id=item.get("source_conversation_id"),
                source_interface=source_interface,
                idempotency_key=f"cmit-promote:{item_id}",
                metadata={
                    "commitment_id": item_id,
                    "commitment_class": item["classification"],
                    "source_conversation_id": item.get("source_conversation_id"),
                },
                now_ms=ts,
            )
            created_rem = c_res["reminder"]
            linked_rem_id = created_rem["id"]
            new_status = "promoted_reminder"
        else:
            if self.personal_os is not None and hasattr(self.personal_os, "upsert_intention"):
                try:
                    self.personal_os.upsert_intention(
                        objective=final_title,
                        status="active",
                        confidence=float(item["confidence"]),
                    )
                except Exception:
                    pass
            new_status = "saved_intention"

        if item.get("linked_open_loop_id") and self.personal_os is not None and hasattr(self.personal_os, "resolve_open_loop"):
            try:
                self.personal_os.resolve_open_loop(str(item["linked_open_loop_id"]), status="resolved", note=f"Promoted to {tgt}")
            except Exception:
                pass

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE pos_commitment_inbox SET status = ?, linked_reminder_id = ?, updated_at_ms = ? WHERE id = ?",
                    (new_status, linked_rem_id, ts, item_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "item_id": item_id, "status": new_status, "reminder": created_rem}

    def dismiss_item(self, item_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT linked_open_loop_id FROM pos_commitment_inbox WHERE id = ?",
                    (item_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"Commitment inbox item '{item_id}' not found.")
                conn.execute(
                    "UPDATE pos_commitment_inbox SET status = 'dismissed', updated_at_ms = ? WHERE id = ?",
                    (ts, item_id),
                )
                conn.commit()
            finally:
                conn.close()
        if row[0] and self.personal_os is not None and hasattr(self.personal_os, "resolve_open_loop"):
            try:
                self.personal_os.resolve_open_loop(str(row[0]), status="dismissed", note="Dismissed from Reminder Inbox")
            except Exception:
                pass
        return {"ok": True, "item_id": item_id, "status": "dismissed"}
