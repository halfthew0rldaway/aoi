"""
Friday Unified Personal Operating System (POS) Orchestrator — Production Hardened.

Composes AOI's existing canonical stores WITHOUT creating parallel databases:
- Tasks & Reminders: `PocketDockRepository` + `TaskIntelligenceService`
- Notes & Knowledge: `SecondBrainStore` (`brain_notes.py`)
- Projects, Goals, Capture Inbox & Routines: `PersonalOSEngine` (`personal_os.py`)
- Calendar Events, Focus Sessions, Audit Log, Bound Confirmation Tokens & Reminder
  Delivery Deduplication: canonical tables inside `ops_state.db` via `PersonalOSEngine._connect()`.

Security & Integrity Guarantees:
- Bound, single-use, 5-minute TTL cryptographic confirmation tokens for all
  moderate/high-risk mutations (delete, merge, bulk archive, breakdown commit).
- Bare `confirmed=True` without a valid bound `confirmation_token` is REJECTED.
- Negative & hypothetical natural-language guardrails prevent accidental mutations.
- Strict allowlist enforced on all personal routines (arbitrary shell execution impossible).
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any

from action_orchestrator import ActionPlanOrchestrator, ConditionalAutomationEngine
from eval_nlp_pipeline import ControlledEvaluationEngine
from nlp_engine import (
    PendingClarificationManager,
    extract_structured_intent,
    validate_extraction,
)
from persistent_scheduler import PersistentScheduler
from task_intelligence import (
    DEFAULT_TZ,
    TaskIntelligenceService,
    _build_notes_meta,
    _extract_recurrence,
    _extract_reminder_at_ms,
    _format_local_due,
    parse_natural_task_input,
    resolve_temporal_expression,
)

CONFIRMATION_TTL_MS = 5 * 60 * 1000  # 5 minutes
SUPPORTED_CHANNELS: frozenset[str] = frozenset(
    {"telegram", "whatsapp", "discord", "desktop_voice", "desktop_text", "desktop_notch", "aoi_web"}
)

_NEGATION_GUARD_RE = re.compile(
    r"\b(jangan\s+(?:hapus|delete|buang|bikin|buat|catet|catat|simpan|ubah|pindahin|reschedule|archive|gabungin|merge|mulai|start)|"
    r"gak\s+usah|ga\s+usah|nggak\s+usah|tidak\s+perlu|tak\s+perlu|"
    r"don'?t\s+(?:delete|remove|create|add|save|change|reschedule|archive|merge|start)|"
    r"never\s*mind|gak\s+jadi|ga\s+jadi|nggak\s+jadi)\b",
    re.I,
)
_HYPOTHETICAL_GUARD_RE = re.compile(
    r"\b(kalau\s+misal(?:nya)?|misal(?:nya)?\s+(?:besok|nanti|gw|gue|aku|kita)|seandainya|"
    r"what\s+if|suppose\s+i|hypothetically|just\s+in\s+case\s+maybe)\b",
    re.I,
)


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()


def _similarity(a: str, b: str) -> float:
    na, nb = _norm_key(a), _norm_key(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def _parse_iso_ms(raw: Any, tz: Any = DEFAULT_TZ) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        v = int(raw)
        return v if v > 10_000_000_000 else v * 1000
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return int(dt.astimezone(timezone.utc).timestamp() * 1000)
    except ValueError:
        return None


def _target_hash(entity: str, action: str, target_ids: list[str]) -> str:
    canonical = json.dumps(
        {
            "entity": entity.strip().lower(),
            "action": action.strip().lower(),
            "targets": sorted(str(t).strip() for t in target_ids if str(t).strip()),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class UnifiedPersonalOS:
    """Single canonical Personal OS orchestrator shared by Notch, Desktop Chat, Voice, and AOI Web."""

    def __init__(
        self,
        *,
        pocketdock_repository: Any,
        personal_os: Any,
        second_brain: Any | None = None,
        ops_engine: Any | None = None,
        reminder_service: Any | None = None,
        tz: Any = DEFAULT_TZ,
    ) -> None:
        self.repo = pocketdock_repository
        self.pos = personal_os
        self.brain = second_brain
        self.ops = ops_engine
        self.tz = tz
        self.tasks_svc = TaskIntelligenceService(pocketdock_repository, tz=tz)
        self._thread_last_task_id: dict[str, str] = {}
        self._local_lock = getattr(personal_os, "_lock", None) or threading.RLock()
        self._schema_ready = False
        self._ensure_schema()
        has_db = self.pos is not None and hasattr(self.pos, "_connect")
        self.clarifications = PendingClarificationManager(
            ttl_seconds=600,
            connect_fn=self._connect if has_db else None,
            lock=self._local_lock if has_db else None,
        )
        if reminder_service is not None:
            self.reminders = reminder_service
            self.scheduler = getattr(reminder_service, "scheduler", None) or (
                PersistentScheduler(connect_fn=self._connect, lock=self._local_lock, tz=tz)
                if has_db
                else None
            )
        else:
            self.scheduler = (
                PersistentScheduler(connect_fn=self._connect, lock=self._local_lock, tz=tz)
                if has_db
                else None
            )
            from reminder_service import ReminderService

            self.reminders = (
                ReminderService(
                    connect_fn=self._connect,
                    lock=self._local_lock,
                    scheduler=self.scheduler,
                    default_tz=str(tz),
                )
                if has_db
                else None
            )
        self.orchestrator = ActionPlanOrchestrator(self)
        self.conditions = ConditionalAutomationEngine(self) if has_db else None
        self.evaluator = ControlledEvaluationEngine(
            connect_fn=self._connect if has_db else None,
            lock=self._local_lock,
            tz=tz,
        )

    # ── Canonical SQLite Tables inside ops_state.db (Zero Parallel DBs) ───────

    def _connect(self) -> sqlite3.Connection:
        if self.pos is not None and hasattr(self.pos, "_connect"):
            return self.pos._connect()
        raise RuntimeError("Canonical PersonalOSEngine SQLite connection unavailable")

    def _ensure_schema(self) -> None:
        if self._schema_ready or self.pos is None or not hasattr(self.pos, "_connect"):
            return
        if hasattr(self.pos, "ensure_schema"):
            self.pos.ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_calendar_events (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        start_at TEXT NOT NULL,
                        end_at TEXT NOT NULL,
                        start_ms INTEGER NOT NULL,
                        end_ms INTEGER NOT NULL,
                        duration_min INTEGER NOT NULL DEFAULT 60,
                        notes TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'scheduled',
                        surface TEXT NOT NULL DEFAULT 'aoi_web',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_cal_start ON pos_calendar_events(start_ms);

                    CREATE TABLE IF NOT EXISTS pos_focus_sessions (
                        id TEXT PRIMARY KEY,
                        topic TEXT NOT NULL,
                        task_id TEXT,
                        project_id TEXT,
                        target_minutes INTEGER NOT NULL DEFAULT 45,
                        actual_minutes INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'active',
                        started_at_ms INTEGER NOT NULL,
                        ended_at_ms INTEGER,
                        surface TEXT NOT NULL DEFAULT 'desktop_voice'
                    );

                    CREATE TABLE IF NOT EXISTS pos_audit_log (
                        id TEXT PRIMARY KEY,
                        timestamp_ms INTEGER NOT NULL,
                        entity TEXT NOT NULL,
                        action TEXT NOT NULL,
                        entity_id TEXT NOT NULL,
                        surface TEXT NOT NULL,
                        risk TEXT NOT NULL DEFAULT 'low',
                        summary TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_audit_ts ON pos_audit_log(timestamp_ms DESC);

                    CREATE TABLE IF NOT EXISTS pos_confirmations (
                        token TEXT PRIMARY KEY,
                        entity TEXT NOT NULL,
                        action TEXT NOT NULL,
                        target_hash TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        risk TEXT NOT NULL DEFAULT 'moderate',
                        expires_at_ms INTEGER NOT NULL,
                        used INTEGER NOT NULL DEFAULT 0,
                        created_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_reminder_deliveries (
                        dedup_key TEXT PRIMARY KEY,
                        task_id TEXT NOT NULL,
                        surface TEXT NOT NULL,
                        delivered_at_ms INTEGER NOT NULL,
                        acked_at_ms INTEGER
                    );

                    CREATE TABLE IF NOT EXISTS pos_reminders (
                        id TEXT PRIMARY KEY,
                        task_id TEXT,
                        event_id TEXT,
                        scheduled_at_ms INTEGER,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        offset_minutes INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'scheduled',
                        muted INTEGER NOT NULL DEFAULT 0,
                        snoozed_until_ms INTEGER,
                        delivery_status TEXT NOT NULL DEFAULT 'pending',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_task ON pos_reminders(task_id);

                    CREATE TABLE IF NOT EXISTS pos_recurrence_rules (
                        id TEXT PRIMARY KEY,
                        task_id TEXT,
                        event_id TEXT,
                        rrule TEXT NOT NULL,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        status TEXT NOT NULL DEFAULT 'active',
                        skipped_dates_json TEXT NOT NULL DEFAULT '[]',
                        next_occurrence_ms INTEGER,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rec_task ON pos_recurrence_rules(task_id);

                    CREATE TABLE IF NOT EXISTS pos_task_relations (
                        parent_task_id TEXT NOT NULL,
                        child_task_id TEXT NOT NULL,
                        relation_type TEXT NOT NULL DEFAULT 'subtask',
                        created_at_ms INTEGER NOT NULL,
                        PRIMARY KEY (parent_task_id, child_task_id)
                    );

                    CREATE TABLE IF NOT EXISTS pos_idempotency_ledger (
                        idempotency_key TEXT PRIMARY KEY,
                        action TEXT NOT NULL,
                        result_json TEXT NOT NULL,
                        created_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_conversation_context (
                        scope_key TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL DEFAULT 'owner',
                        last_task_id TEXT,
                        last_event_id TEXT,
                        last_project_id TEXT,
                        last_channel TEXT,
                        entity_refs_json TEXT NOT NULL DEFAULT '[]',
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_memory_entries (
                        id TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL DEFAULT 'owner',
                        category TEXT NOT NULL,
                        content TEXT NOT NULL,
                        provenance TEXT NOT NULL DEFAULT 'user_explicit',
                        confidence REAL NOT NULL DEFAULT 0.9,
                        status TEXT NOT NULL DEFAULT 'active',
                        superseded_by_id TEXT,
                        source_channel TEXT NOT NULL DEFAULT 'aoi_web',
                        source_message_id TEXT,
                        entity_tags_json TEXT NOT NULL DEFAULT '[]',
                        expires_at_ms INTEGER,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_mem_owner_status ON pos_memory_entries(owner_id, status);

                    CREATE TABLE IF NOT EXISTS pos_transactions (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        amount REAL NOT NULL,
                        currency TEXT NOT NULL DEFAULT 'IDR',
                        direction TEXT NOT NULL DEFAULT 'expense',
                        category TEXT NOT NULL DEFAULT 'general',
                        occurred_at_ms INTEGER NOT NULL,
                        source_channel TEXT NOT NULL DEFAULT 'aoi_web',
                        idempotency_key TEXT,
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_tx_occurred ON pos_transactions(occurred_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Persistent Audit Log ──────────────────────────────────────────────────

    def _record_audit(
        self,
        *,
        entity: str,
        action: str,
        entity_id: str,
        surface: str,
        summary: str,
        risk: str = "low",
    ) -> dict[str, Any]:
        self._ensure_schema()
        entry = {
            "id": f"aud-{uuid.uuid4().hex[:10]}",
            "timestamp_ms": int(time.time() * 1000),
            "entity": entity,
            "action": action,
            "entity_id": str(entity_id),
            "surface": surface,
            "risk": risk,
            "summary": summary,
        }
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_audit_log
                        (id, timestamp_ms, entity, action, entity_id, surface, risk, summary)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry["id"],
                        entry["timestamp_ms"],
                        entry["entity"],
                        entry["action"],
                        entry["entity_id"],
                        entry["surface"],
                        entry["risk"],
                        entry["summary"],
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return entry

    def get_audit_log(self, limit: int = 30) -> list[dict[str, Any]]:
        self._ensure_schema()
        lim = max(1, min(200, int(limit)))
        with self._local_lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM pos_audit_log ORDER BY timestamp_ms DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    # ── Bound, Single-Use, TTL Confirmation Tokens ────────────────────────────

    def _issue_confirmation(
        self,
        *,
        entity: str,
        action: str,
        target_ids: list[str],
        payload: dict[str, Any],
        risk: str = "moderate",
        ttl_ms: int = CONFIRMATION_TTL_MS,
    ) -> tuple[str, int]:
        self._ensure_schema()
        now_ms = int(time.time() * 1000)
        expires_at_ms = now_ms + max(1000, int(ttl_ms))
        token = f"cfm-{secrets.token_urlsafe(18)}"
        t_hash = _target_hash(entity, action, target_ids)
        with self._local_lock:
            conn = self._connect()
            try:
                # Prune expired tokens older than 1 hour to keep ops_state.db lean
                conn.execute("DELETE FROM pos_confirmations WHERE expires_at_ms < ?", (now_ms - 3_600_000,))
                conn.execute(
                    """
                    INSERT INTO pos_confirmations
                        (token, entity, action, target_hash, payload_json, risk, expires_at_ms, used, created_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        token,
                        entity.strip().lower(),
                        action.strip().lower(),
                        t_hash,
                        json.dumps(payload, ensure_ascii=False),
                        risk,
                        expires_at_ms,
                        now_ms,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return token, expires_at_ms

    def _consume_confirmation(
        self,
        *,
        token: str | None,
        entity: str,
        action: str,
        target_ids: list[str],
    ) -> dict[str, Any]:
        """Atomically verify and consume a bound, single-use confirmation token."""
        self._ensure_schema()
        tok = (token or "").strip()
        if not tok:
            return {"ok": False, "error": "confirmation_token_required", "message": "Token konfirmasi diperlukan untuk aksi ini."}
        now_ms = int(time.time() * 1000)
        expected_hash = _target_hash(entity, action, target_ids)
        ent = entity.strip().lower()
        act = action.strip().lower()
        with self._local_lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM pos_confirmations WHERE token = ?", (tok,)).fetchone()
                if not row:
                    return {"ok": False, "error": "confirmation_not_found", "message": "Token konfirmasi tidak ditemukan."}
                if int(row["used"]) != 0:
                    return {"ok": False, "error": "confirmation_already_used", "message": "Token konfirmasi sudah pernah dipakai."}
                if int(row["expires_at_ms"]) < now_ms:
                    return {"ok": False, "error": "confirmation_expired", "message": "Preview konfirmasi sudah kedaluwarsa. Ulangi preview."}
                if str(row["entity"]) != ent or str(row["action"]) != act or str(row["target_hash"]) != expected_hash:
                    return {
                        "ok": False,
                        "error": "confirmation_target_mismatch",
                        "message": "Token konfirmasi tidak cocok dengan operasi atau target yang diminta.",
                    }
                cur = conn.execute(
                    "UPDATE pos_confirmations SET used = 1 WHERE token = ? AND used = 0",
                    (tok,),
                )
                conn.commit()
                if cur.rowcount != 1:
                    return {"ok": False, "error": "confirmation_already_used", "message": "Token konfirmasi sudah pernah dipakai."}
                return {"ok": True, "payload": json.loads(str(row["payload_json"] or "{}"))}
            finally:
                conn.close()

    async def execute_confirmed_token(
        self,
        confirmation_token: str,
        *,
        surface: str = "aoi_web",
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Execute the exact previously previewed operation bound to `confirmation_token`."""
        self._ensure_schema()
        tok = (confirmation_token or "").strip()
        if not tok:
            return {"ok": False, "error": "confirmation_token_required"}
        with self._local_lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM pos_confirmations WHERE token = ?", (tok,)).fetchone()
            finally:
                conn.close()
        if not row:
            return {"ok": False, "error": "confirmation_not_found"}
        payload = json.loads(str(row["payload_json"] or "{}"))
        return await self.execute_crud(
            entity=str(row["entity"]),
            action=str(row["action"]),
            entity_id=payload.get("entity_id"),
            data=payload.get("data") if isinstance(payload.get("data"), dict) else payload,
            confirmation_token=tok,
            surface=surface,
            thread_id=thread_id,
        )

    # ── Reminder Delivery & Ack Tracking (Cross-Surface Dedup) ────────────────

    def record_reminder_ack(self, dedup_key: str, *, task_id: str = "", surface: str = "desktop_notch") -> dict[str, Any]:
        self._ensure_schema()
        key = (dedup_key or "").strip()
        if not key:
            return {"ok": False, "error": "dedup_key is required"}
        now_ms = int(time.time() * 1000)
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_reminder_deliveries (dedup_key, task_id, surface, delivered_at_ms, acked_at_ms)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(dedup_key) DO UPDATE SET
                        acked_at_ms = excluded.acked_at_ms
                    """,
                    (key, task_id, surface, now_ms, now_ms),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "dedup_key": key, "acked_at_ms": now_ms}

    def filter_unacked_reminders(self, reminders: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self._ensure_schema()
        if not reminders:
            return []
        keys = [str(r.get("dedup_key") or "") for r in reminders if r.get("dedup_key")]
        if not keys:
            return reminders
        with self._local_lock:
            conn = self._connect()
            try:
                placeholders = ",".join("?" for _ in keys)
                rows = conn.execute(
                    f"SELECT dedup_key FROM pos_reminder_deliveries WHERE acked_at_ms IS NOT NULL AND dedup_key IN ({placeholders})",
                    keys,
                ).fetchall()
                acked = {str(r["dedup_key"]) for r in rows}
            finally:
                conn.close()
        return [r for r in reminders if str(r.get("dedup_key") or "") not in acked]

    # ── Duplicate Detection & Safe Merge (Tasks) ──────────────────────────────

    async def find_duplicate_tasks(self, threshold: float = 0.78) -> list[dict[str, Any]]:
        listed = await self.repo.list_tasks()
        open_tasks = [
            t
            for t in listed.get("tasks", [])
            if str(t.get("statusName") or "").upper() != "DONE"
            and "[archived]" not in str(t.get("notes") or "")
            and "[deleted]" not in str(t.get("notes") or "")
        ]
        pairs: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for i in range(len(open_tasks)):
            for j in range(i + 1, len(open_tasks)):
                a, b = open_tasks[i], open_tasks[j]
                sim = _similarity(str(a.get("title") or ""), str(b.get("title") or ""))
                if sim >= threshold:
                    key = (str(a["id"]), str(b["id"]))
                    if key not in seen:
                        seen.add(key)
                        pairs.append(
                            {
                                "primary_id": str(a["id"]),
                                "primary_title": str(a.get("title") or ""),
                                "duplicate_id": str(b["id"]),
                                "duplicate_title": str(b.get("title") or ""),
                                "similarity": round(sim, 3),
                            }
                        )
        return pairs

    async def merge_duplicate_tasks(
        self,
        *,
        primary_id: str | None = None,
        duplicate_id: str | None = None,
        confirmation_token: str | None = None,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        listed = await self.repo.list_tasks()
        by_id = {str(t.get("id") or ""): t for t in listed.get("tasks", [])}

        if not primary_id or not duplicate_id:
            dups = await self.find_duplicate_tasks()
            if not dups:
                return {"ok": True, "merged": False, "summary": "Tidak ditemukan task duplikat saat ini."}
            pair = dups[0]
            primary_id = pair["primary_id"]
            duplicate_id = pair["duplicate_id"]
            candidates = dups[:5]
        else:
            candidates = [{"primary_id": primary_id, "duplicate_id": duplicate_id}]

        primary = by_id.get(primary_id)
        dup = by_id.get(duplicate_id)
        if not primary or not dup:
            return {"ok": False, "error": "Primary or duplicate task not found."}
        if primary_id == duplicate_id:
            return {"ok": False, "error": "Cannot merge a task with itself."}

        target_ids = [primary_id, duplicate_id]
        if not confirmation_token:
            token, exp_ms = self._issue_confirmation(
                entity="task",
                action="merge",
                target_ids=target_ids,
                payload={"data": {"primary_id": primary_id, "duplicate_id": duplicate_id}},
                risk="moderate",
            )
            return {
                "ok": True,
                "requires_confirmation": True,
                "confirmation_token": token,
                "confirmation_expires_at_ms": exp_ms,
                "risk": "moderate",
                "entity": "task",
                "action": "merge",
                "target_ids": target_ids,
                "candidates": candidates,
                "summary": f"Ditemukan task mirip: \"{primary.get('title')}\" & \"{dup.get('title')}\". Konfirmasi untuk gabungkan?",
            }

        verdict = self._consume_confirmation(
            token=confirmation_token,
            entity="task",
            action="merge",
            target_ids=target_ids,
        )
        if not verdict["ok"]:
            return verdict

        now_ms = int(time.time() * 1000)
        # Preserve earliest due date, earliest reminder_at, recurrence, highest priority, and combined notes!
        merged_due = min([int(d) for d in [primary.get("dueAt"), dup.get("dueAt")] if d], default=None)
        rem_a, rem_b = _extract_reminder_at_ms(primary), _extract_reminder_at_ms(dup)
        merged_rem = min([r for r in [rem_a, rem_b] if r], default=None)
        merged_rec = _extract_recurrence(primary) or _extract_recurrence(dup)
        merged_prio = max(int(primary.get("priorityWeight") or 2), int(dup.get("priorityWeight") or 2))

        raw_notes = " | ".join(
            [str(n).strip() for n in [primary.get("notes"), dup.get("notes")] if n and str(n).strip()]
        ) or None
        merged_notes = _build_notes_meta(
            raw_notes,
            reminder_at_ms=merged_rem,
            recurrence=merged_rec,
        )

        updated_primary = {
            **primary,
            "dueAt": merged_due,
            "priorityWeight": merged_prio,
            "notes": merged_notes,
            "updatedAt": now_ms,
        }
        archived_dup = {
            **dup,
            "statusName": "DONE",
            "notes": f"{dup.get('notes') or ''} [merged_into:{primary_id}]".strip(),
            "updatedAt": now_ms,
            "completedAt": now_ms,
        }
        res = await self.repo.push_tasks([updated_primary, archived_dup])
        self._record_audit(
            entity="task",
            action="merge",
            entity_id=primary_id,
            surface=surface,
            risk="moderate",
            summary=f"Merged '{dup.get('title')}' ({duplicate_id}) into '{primary.get('title')}' ({primary_id})",
        )
        return {
            "ok": True,
            "merged": True,
            "task": updated_primary,
            "archived_duplicate": archived_dup,
            "summary": f"Sip, \"{dup.get('title')}\" berhasil digabung ke \"{primary.get('title')}\".",
            **res,
        }

    async def bulk_archive_completed_tasks(
        self,
        *,
        confirmation_token: str | None = None,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        listed = await self.repo.list_tasks()
        completed = [
            t
            for t in listed.get("tasks", [])
            if str(t.get("statusName") or "").upper() == "DONE"
            and "[archived]" not in str(t.get("notes") or "")
            and "[deleted]" not in str(t.get("notes") or "")
        ]
        if not completed:
            return {"ok": True, "archived_count": 0, "summary": "Tidak ada task selesai yang perlu di-archive."}

        target_ids = [str(t["id"]) for t in completed]
        if not confirmation_token:
            token, exp_ms = self._issue_confirmation(
                entity="task",
                action="bulk_archive_completed",
                target_ids=target_ids,
                payload={"data": {"target_ids": target_ids}},
                risk="moderate",
            )
            return {
                "ok": True,
                "requires_confirmation": True,
                "confirmation_token": token,
                "confirmation_expires_at_ms": exp_ms,
                "risk": "moderate",
                "entity": "task",
                "action": "bulk_archive_completed",
                "affected_count": len(completed),
                "target_ids": target_ids,
                "preview": [{"id": t["id"], "title": t.get("title")} for t in completed[:10]],
                "summary": f"Ada {len(completed)} task selesai yang siap di-archive. Konfirmasi untuk lanjut?",
            }

        verdict = self._consume_confirmation(
            token=confirmation_token,
            entity="task",
            action="bulk_archive_completed",
            target_ids=target_ids,
        )
        if not verdict["ok"]:
            return verdict

        now_ms = int(time.time() * 1000)
        updates = [
            {**t, "notes": f"{t.get('notes') or ''} [archived]".strip(), "updatedAt": now_ms}
            for t in completed
        ]
        res = await self.repo.push_tasks(updates)
        self._record_audit(
            entity="task",
            action="bulk_archive",
            entity_id=f"{len(updates)}_tasks",
            surface=surface,
            risk="moderate",
            summary=f"Archived {len(updates)} completed tasks",
        )
        return {
            "ok": True,
            "archived_count": len(updates),
            "summary": f"Beres! {len(updates)} task selesai sudah di-archive.",
            **res,
        }

    async def restore_task(self, task_id: str, *, surface: str = "aoi_web") -> dict[str, Any]:
        listed = await self.repo.list_tasks()
        target = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == task_id), None)
        if not target:
            return {"ok": False, "error": f"Task '{task_id}' not found."}
        now_ms = int(time.time() * 1000)
        clean_notes = re.sub(r"\s*\[(?:archived|deleted|merged_into:[^\]]+)\]", "", str(target.get("notes") or "")).strip() or None
        restored = {
            **target,
            "statusName": "TODO",
            "notes": clean_notes,
            "completedAt": None,
            "updatedAt": now_ms,
        }
        res = await self.repo.push_tasks([restored])
        self._record_audit(
            entity="task",
            action="restore",
            entity_id=task_id,
            surface=surface,
            summary=f"Restored task '{target.get('title')}' to active TODO",
        )
        return {"ok": True, "task": restored, "summary": f"Task \"{target.get('title')}\" berhasil dikembalikan ke aktif.", **res}

    # ── Structured Project / Task Breakdown Proposal & Confirmed Commit ───────

    def propose_task_breakdown(self, objective: str) -> dict[str, Any]:
        clean = objective.strip()
        if not clean:
            return {"ok": False, "error": "Objective is required for breakdown."}
        low = clean.lower()
        if any(k in low for k in ("skripsi", "thesis", "capstone", "tugas akhir")):
            steps = [
                "Finalisasi topik & rumusan masalah",
                "Susun metodologi & studi literatur",
                "Konsultasi dan validasi dengan dosen pembimbing",
                "Kumpulkan dataset / kebutuhan sistem",
                "Implementasi prototipe inti",
                "Pengujian, evaluasi, dan perbaikan bug",
                "Finalisasi laporan & slide sidang",
            ]
        elif any(k in low for k in ("deploy", "server", "vps", "release", "launch")):
            steps = [
                "Audit konfigurasi environment & secrets",
                "Jalankan automated test suite & build",
                "Backup database dan snapshot state saat ini",
                "Deploy update ke staging/VPS",
                "Verifikasi healthcheck, logs, dan rollback path",
            ]
        else:
            steps = [
                f"Definisikan scope & kriteria selesai untuk {clean}",
                f"Kumpulkan referensi dan kebutuhan awal {clean}",
                f"Eksekusi milestone inti {clean}",
                f"Review, uji, dan rapikan hasil akhir {clean}",
            ]
        token, exp_ms = self._issue_confirmation(
            entity="task",
            action="commit_breakdown",
            target_ids=[_norm_key(clean)],
            payload={"data": {"objective": clean, "steps": steps}},
            risk="moderate",
        )
        return {
            "ok": True,
            "requires_confirmation": True,
            "confirmation_token": token,
            "confirmation_expires_at_ms": exp_ms,
            "risk": "moderate",
            "entity": "task",
            "action": "commit_breakdown",
            "objective": clean,
            "proposed_subtasks": [{"order": i + 1, "title": s} for i, s in enumerate(steps)],
            "summary": f"Rencana breakdown untuk \"{clean}\" ({len(steps)} langkah). Konfirmasi untuk masukin semua ke PocketDock?",
        }

    # ── Canonical SQLite Calendar & Conflict Detection ────────────────────────

    def _list_calendar_events(self, *, include_cancelled: bool = False) -> list[dict[str, Any]]:
        self._ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                if include_cancelled:
                    rows = conn.execute("SELECT * FROM pos_calendar_events ORDER BY start_ms ASC").fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM pos_calendar_events WHERE status NOT IN ('cancelled', 'deleted') ORDER BY start_ms ASC"
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_calendar_event(self, event_id: str) -> dict[str, Any] | None:
        self._ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM pos_calendar_events WHERE id = ?", (event_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def create_calendar_event(
        self,
        *,
        title: str,
        start_iso: str,
        duration_min: int = 60,
        notes: str = "",
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        self._ensure_schema()
        clean_title = (title or "").strip()
        if not clean_title:
            return {"ok": False, "error": "Event title is required."}
        start_ms = _parse_iso_ms(start_iso, self.tz)
        if not start_ms:
            return {"ok": False, "error": "Valid start_iso is required."}
        dur = max(15, min(24 * 60, int(duration_min)))
        end_ms = start_ms + dur * 60_000
        start_dt = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        end_dt = datetime.fromtimestamp(end_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        now_ms = int(time.time() * 1000)

        ev_id = f"cal-{uuid.uuid4().hex[:10]}"
        event = {
            "id": ev_id,
            "title": clean_title,
            "start_at": start_dt.isoformat(),
            "end_at": end_dt.isoformat(),
            "start_ms": start_ms,
            "end_ms": end_ms,
            "duration_min": dur,
            "notes": notes,
            "status": "scheduled",
            "surface": surface,
            "created_at_ms": now_ms,
            "updated_at_ms": now_ms,
        }
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_calendar_events
                        (id, title, start_at, end_at, start_ms, end_ms, duration_min, notes, status, surface, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event["id"],
                        event["title"],
                        event["start_at"],
                        event["end_at"],
                        event["start_ms"],
                        event["end_ms"],
                        event["duration_min"],
                        event["notes"],
                        event["status"],
                        event["surface"],
                        event["created_at_ms"],
                        event["updated_at_ms"],
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        conflicts = self.detect_schedule_conflicts(target_date=start_dt.date().isoformat())
        self._record_audit(
            entity="calendar",
            action="create",
            entity_id=event["id"],
            surface=surface,
            summary=f"Scheduled '{event['title']}' at {start_dt.strftime('%d %b %H:%M')}",
        )
        return {"ok": True, "event": event, "conflicts": conflicts["conflicts"]}

    def update_calendar_event(
        self,
        event_id: str,
        *,
        title: str | None = None,
        start_iso: str | None = None,
        duration_min: int | None = None,
        notes: str | None = None,
        status: str | None = None,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        existing = self.get_calendar_event(event_id)
        if not existing:
            return {"ok": False, "error": f"Calendar event '{event_id}' not found."}
        new_title = title.strip() if title and title.strip() else existing["title"]
        new_dur = max(15, min(24 * 60, int(duration_min))) if duration_min is not None else int(existing["duration_min"])
        if start_iso:
            new_start_ms = _parse_iso_ms(start_iso, self.tz)
            if not new_start_ms:
                return {"ok": False, "error": "Invalid start_iso."}
        else:
            new_start_ms = int(existing["start_ms"])
        new_end_ms = new_start_ms + new_dur * 60_000
        start_dt = datetime.fromtimestamp(new_start_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        end_dt = datetime.fromtimestamp(new_end_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        new_notes = existing["notes"] if notes is None else notes
        new_status = status or existing["status"]
        now_ms = int(time.time() * 1000)

        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE pos_calendar_events
                    SET title = ?, start_at = ?, end_at = ?, start_ms = ?, end_ms = ?,
                        duration_min = ?, notes = ?, status = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (
                        new_title,
                        start_dt.isoformat(),
                        end_dt.isoformat(),
                        new_start_ms,
                        new_end_ms,
                        new_dur,
                        new_notes,
                        new_status,
                        now_ms,
                        event_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        updated = self.get_calendar_event(event_id)
        self._record_audit(entity="calendar", action="update", entity_id=event_id, surface=surface, summary=f"Updated event '{new_title}' (status={new_status})")
        return {"ok": True, "event": updated}

    def detect_schedule_conflicts(self, *, target_date: str | None = None) -> dict[str, Any]:
        events = self._list_calendar_events(include_cancelled=False)
        parsed: list[tuple[int, int, dict[str, Any]]] = []
        for ev in events:
            s_ms = ev.get("start_ms") or _parse_iso_ms(ev.get("start_at") or ev.get("start"), self.tz)
            e_ms = ev.get("end_ms") or _parse_iso_ms(ev.get("end_at") or ev.get("end"), self.tz)
            if not s_ms:
                continue
            if not e_ms or e_ms <= s_ms:
                e_ms = s_ms + 60 * 60_000
            if target_date:
                ev_day = datetime.fromtimestamp(s_ms / 1000, tz=timezone.utc).astimezone(self.tz).date().isoformat()
                if ev_day != target_date:
                    continue
            parsed.append((int(s_ms), int(e_ms), ev))

        parsed.sort(key=lambda x: x[0])
        conflicts: list[dict[str, Any]] = []
        for i in range(len(parsed)):
            for j in range(i + 1, len(parsed)):
                s1, e1, a = parsed[i]
                s2, e2, b = parsed[j]
                if s2 < e1:
                    conflicts.append(
                        {
                            "event_a_id": a.get("id"),
                            "event_a": a.get("title"),
                            "event_b_id": b.get("id"),
                            "event_b": b.get("title"),
                            "overlap_minutes": int((min(e1, e2) - s2) / 60_000),
                        }
                    )
        total_busy_min = sum(int((e - s) / 60_000) for s, e, _ in parsed)
        return {
            "ok": True,
            "date": target_date,
            "event_count": len(parsed),
            "total_busy_minutes": total_busy_min,
            "is_heavy": total_busy_min >= 300 or len(conflicts) > 0,
            "conflicts": conflicts,
        }

    # ── Canonical SQLite Focus Sessions ───────────────────────────────────────

    def manage_focus_session(
        self,
        *,
        action: str,
        topic: str = "",
        task_id: str | None = None,
        project_id: str | None = None,
        duration_minutes: int = 45,
        session_id: str | None = None,
        surface: str = "desktop_voice",
    ) -> dict[str, Any]:
        self._ensure_schema()
        now_ms = int(time.time() * 1000)
        act = action.lower()

        if act == "list":
            with self._local_lock:
                conn = self._connect()
                try:
                    rows = conn.execute("SELECT * FROM pos_focus_sessions ORDER BY started_at_ms DESC LIMIT 50").fetchall()
                    return {"ok": True, "sessions": [dict(r) for r in rows]}
                finally:
                    conn.close()

        if act == "get":
            if not session_id:
                return {"ok": False, "error": "session_id is required."}
            with self._local_lock:
                conn = self._connect()
                try:
                    row = conn.execute("SELECT * FROM pos_focus_sessions WHERE id = ?", (session_id,)).fetchone()
                    return {"ok": True, "session": dict(row)} if row else {"ok": False, "error": "Focus session not found."}
                finally:
                    conn.close()

        if act in ("start", "create"):
            sid = f"foc-{uuid.uuid4().hex[:8]}"
            sess = {
                "id": sid,
                "topic": topic.strip() or "Deep Focus",
                "task_id": task_id,
                "project_id": project_id,
                "target_minutes": max(5, min(240, int(duration_minutes))),
                "actual_minutes": 0,
                "status": "active",
                "started_at_ms": now_ms,
                "ended_at_ms": None,
                "surface": surface,
            }
            with self._local_lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO pos_focus_sessions
                            (id, topic, task_id, project_id, target_minutes, actual_minutes, status, started_at_ms, ended_at_ms, surface)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sess["id"],
                            sess["topic"],
                            sess["task_id"],
                            sess["project_id"],
                            sess["target_minutes"],
                            sess["actual_minutes"],
                            sess["status"],
                            sess["started_at_ms"],
                            sess["ended_at_ms"],
                            sess["surface"],
                        ),
                    )
                    conn.commit()
                finally:
                    conn.close()
            self._record_audit(entity="focus", action="start", entity_id=sid, surface=surface, summary=f"Started focus '{sess['topic']}' ({sess['target_minutes']}m)")
            return {"ok": True, "session": sess, "summary": f"Mode fokus dimulai untuk \"{sess['topic']}\" ({sess['target_minutes']} menit)."}

        with self._local_lock:
            conn = self._connect()
            try:
                if session_id:
                    row = conn.execute("SELECT * FROM pos_focus_sessions WHERE id = ?", (session_id,)).fetchone()
                else:
                    row = conn.execute(
                        "SELECT * FROM pos_focus_sessions WHERE status IN ('active', 'paused') ORDER BY started_at_ms DESC LIMIT 1"
                    ).fetchone()
                if not row:
                    return {"ok": False, "error": "No active focus session found."}
                target = dict(row)
                if act == "pause":
                    conn.execute("UPDATE pos_focus_sessions SET status = 'paused' WHERE id = ?", (target["id"],))
                    conn.commit()
                    target["status"] = "paused"
                    return {"ok": True, "session": target, "summary": f"Focus session \"{target['topic']}\" dijeda."}
                if act == "resume":
                    conn.execute("UPDATE pos_focus_sessions SET status = 'active' WHERE id = ?", (target["id"],))
                    conn.commit()
                    target["status"] = "active"
                    return {"ok": True, "session": target, "summary": f"Focus session \"{target['topic']}\" dilanjutkan."}
                if act in ("complete", "stop", "end"):
                    actual = max(1, int(round((now_ms - int(target["started_at_ms"])) / 60_000)))
                    conn.execute(
                        "UPDATE pos_focus_sessions SET status = 'completed', ended_at_ms = ?, actual_minutes = ? WHERE id = ?",
                        (now_ms, actual, target["id"]),
                    )
                    conn.commit()
                    target["status"] = "completed"
                    target["ended_at_ms"] = now_ms
                    target["actual_minutes"] = actual
                    self._record_audit(entity="focus", action="complete", entity_id=target["id"], surface=surface, summary=f"Completed focus '{target['topic']}' ({actual}m)")
                    return {"ok": True, "session": target, "summary": f"Mantap! Sesi fokus \"{target['topic']}\" selesai ({actual} menit)."}
            finally:
                conn.close()
        return {"ok": False, "error": f"Unsupported focus action '{action}'."}

    # ── Personal Daily Briefing ───────────────────────────────────────────────

    async def build_personal_briefing(self, *, now: datetime | None = None) -> dict[str, Any]:
        now_dt = (now or datetime.now(self.tz)).astimezone(self.tz)
        today_str = now_dt.date().isoformat()
        now_ms = int(now_dt.astimezone(timezone.utc).timestamp() * 1000)
        end_today_ms = int(
            datetime(now_dt.year, now_dt.month, now_dt.day, 23, 59, 59, tzinfo=self.tz)
            .astimezone(timezone.utc)
            .timestamp()
            * 1000
        )

        listed = await self.repo.list_tasks()
        open_tasks = [
            t
            for t in listed.get("tasks", [])
            if str(t.get("statusName") or "").upper() != "DONE"
            and "[archived]" not in str(t.get("notes") or "")
            and "[deleted]" not in str(t.get("notes") or "")
        ]
        overdue = [t for t in open_tasks if t.get("dueAt") and int(t["dueAt"]) < now_ms]
        due_today = [t for t in open_tasks if t.get("dueAt") and now_ms <= int(t["dueAt"]) <= end_today_ms]
        followups = [t for t in open_tasks if "follow" in str(t.get("title") or "").lower()]
        high_prio = [t for t in open_tasks if int(t.get("priorityWeight") or 2) >= 3]

        cal_info = self.detect_schedule_conflicts(target_date=today_str)
        projects = self.pos.list_projects() if self.pos and hasattr(self.pos, "list_projects") else []
        active_projects = [p for p in projects if str(p.get("status") or "").lower() == "active"]
        inbox = self.pos.list_content_inbox_items(limit=20) if self.pos and hasattr(self.pos, "list_content_inbox_items") else []
        pending_inbox = [i for i in inbox if str(i.get("status") or "").lower() in ("new", "staged", "pending")]
        focus_list = self.manage_focus_session(action="list").get("sessions", [])
        active_focus = next((s for s in focus_list if s.get("status") == "active"), None)

        recommendations: list[str] = []
        if overdue:
            recommendations.append(f"Prioritaskan {len(overdue)} task overdue: {overdue[0].get('title')}.")
        if cal_info["conflicts"]:
            c0 = cal_info["conflicts"][0]
            recommendations.append(f"Ada jadwal bentrok antara {c0['event_a']} dan {c0['event_b']} ({c0['overlap_minutes']}m).")
        if followups:
            recommendations.append(f"Ada {len(followups)} follow-up terbuka ({followups[0].get('title')}).")

        parts = []
        if due_today:
            parts.append(f"{len(due_today)} deadline hari ini")
        if overdue:
            parts.append(f"{len(overdue)} overdue")
        if cal_info["event_count"]:
            parts.append(f"{cal_info['event_count']} jadwal")
        if followups:
            parts.append(f"{len(followups)} follow-up")
        headline = (
            f"Daily Briefing ({now_dt.strftime('%a, %d %b')}): " + ", ".join(parts) + "."
            if parts
            else f"Daily Briefing ({now_dt.strftime('%a, %d %b')}): Agenda hari ini bersih, belum ada deadline mendesak."
        )

        return {
            "ok": True,
            "date": today_str,
            "headline": headline,
            "counts": {
                "open_tasks": len(open_tasks),
                "due_today": len(due_today),
                "overdue": len(overdue),
                "high_priority": len(high_prio),
                "followups": len(followups),
                "events_today": cal_info["event_count"],
                "conflicts_today": len(cal_info["conflicts"]),
                "active_projects": len(active_projects),
                "pending_inbox": len(pending_inbox),
            },
            "active_focus": active_focus,
            "due_today": due_today[:6],
            "overdue": overdue[:6],
            "conflicts": cal_info["conflicts"],
            "recommendations": recommendations,
        }

    # ── Phase 2: Idempotency, Reminders, Recurrence, Subtasks & Batch Ops ────

    def _idempotency_get(self, key: str) -> dict[str, Any] | None:
        if not key:
            return None
        self._ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT result_json FROM pos_idempotency_ledger WHERE idempotency_key = ?",
                    (key,),
                ).fetchone()
                if row:
                    return json.loads(row[0])
            finally:
                conn.close()
        return None

    def _idempotency_record(self, key: str, action: str, result: dict[str, Any]) -> None:
        if not key:
            return
        self._ensure_schema()
        now_ms = int(time.time() * 1000)
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO pos_idempotency_ledger (idempotency_key, action, result_json, created_at_ms) VALUES (?, ?, ?, ?)",
                    (key, action, json.dumps(result, ensure_ascii=False, default=str), now_ms),
                )
                conn.commit()
            finally:
                conn.close()

    def create_reminder(
        self,
        *,
        task_id: str | None = None,
        event_id: str | None = None,
        scheduled_at_ms: int | None = None,
        offset_minutes: int = 0,
        surface: str = "aoi_web",
        title: str | None = None,
        rrule: str | None = None,
        priority: str = "normal",
        category: str = "personal",
    ) -> dict[str, Any]:
        """Create an independent canonical reminder entity (always delivery_status='pending', never claims delivered on create)."""
        self._ensure_schema()
        if not task_id and not event_id and not (title or "").strip():
            return {"ok": False, "error": "task_id, event_id, or title is required."}
        if self.reminders is not None:
            res = self.reminders.create_reminder(
                title=(title or f"Reminder ({task_id or event_id})").strip(),
                task_id=task_id,
                event_id=event_id,
                scheduled_at_ms=scheduled_at_ms,
                offset_minutes=int(offset_minutes or 0),
                rrule=rrule,
                priority=priority,
                category=category,
                source_interface=surface,
            )
            self._record_audit(
                entity="reminder",
                action="create",
                entity_id=str(res["reminder"]["id"]),
                surface=surface,
                summary=f"Created reminder {res['reminder']['id']} (pending)",
            )
            return res
        now_ms = int(time.time() * 1000)
        rid = f"rem-{uuid.uuid4().hex[:10]}"
        row = {
            "id": rid,
            "task_id": task_id,
            "event_id": event_id,
            "scheduled_at_ms": scheduled_at_ms,
            "timezone": str(self.tz),
            "offset_minutes": int(offset_minutes or 0),
            "status": "scheduled",
            "muted": False,
            "snoozed_until_ms": None,
            "delivery_status": "pending",
            "created_at_ms": now_ms,
            "updated_at_ms": now_ms,
        }
        return {"ok": True, "reminder": row, "scheduled_job": None}

    def list_reminders(self, *, task_id: str | None = None, include_muted: bool = True) -> list[dict[str, Any]]:
        self._ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                sql = "SELECT id, task_id, event_id, scheduled_at_ms, timezone, offset_minutes, status, muted, snoozed_until_ms, delivery_status, created_at_ms, updated_at_ms FROM pos_reminders WHERE 1=1"
                params: list[Any] = []
                if task_id:
                    sql += " AND task_id = ?"
                    params.append(task_id)
                if not include_muted:
                    sql += " AND muted = 0 AND status != 'muted'"
                sql += " ORDER BY created_at_ms ASC"
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "task_id": r[1],
                "event_id": r[2],
                "scheduled_at_ms": r[3],
                "timezone": r[4],
                "offset_minutes": r[5],
                "status": r[6],
                "muted": bool(r[7]),
                "snoozed_until_ms": r[8],
                "delivery_status": r[9],
                "created_at_ms": r[10],
                "updated_at_ms": r[11],
            }
            for r in rows
        ]

    def mute_reminders_for_task(self, task_id: str, *, muted: bool = True, surface: str = "aoi_web") -> dict[str, Any]:
        """Persistently mute/unmute reminders for a task WITHOUT modifying or deleting the underlying task."""
        self._ensure_schema()
        if not task_id:
            return {"ok": False, "error": "task_id is required."}
        rem_svc = getattr(self, "reminders", None)
        if rem_svc is not None and hasattr(rem_svc, "update_reminder"):
            listed = rem_svc.list_reminders(task_id=task_id, include_muted=True, page_size=50)["items"]
            affected = 0
            for rem in listed:
                if rem.get("lifecycle_state") in ("completed", "cancelled"):
                    continue
                rem_svc.update_reminder(rem["id"], {"muted": muted}, source_interface=surface)
                affected += 1
            act = "mute" if muted else "unmute"
            self._record_audit(entity="reminder", action=act, entity_id=task_id, surface=surface, summary=f"Reminders {act}d for task {task_id} (task untouched)")
            return {"ok": True, "task_id": task_id, "muted": muted, "affected_reminders": affected, "cancelled_jobs": affected if muted else 0, "task_deleted": False}
        now_ms = int(time.time() * 1000)
        new_status = "muted" if muted else "scheduled"
        with self._local_lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE pos_reminders SET muted = ?, status = ?, updated_at_ms = ? WHERE task_id = ?",
                    (1 if muted else 0, new_status, now_ms, task_id),
                )
                affected = cur.rowcount
                if affected == 0 and muted:
                    # Record explicit muted reminder sentinel so future polls respect reminder mute
                    rid = f"rem-{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        """
                        INSERT INTO pos_reminders
                        (id, task_id, event_id, scheduled_at_ms, timezone, offset_minutes, status, muted, snoozed_until_ms, delivery_status, created_at_ms, updated_at_ms)
                        VALUES (?, ?, NULL, NULL, ?, 0, 'muted', 1, NULL, 'muted', ?, ?)
                        """,
                        (rid, task_id, str(self.tz), now_ms, now_ms),
                    )
                    affected = 1
                conn.commit()
            finally:
                conn.close()
        act = "mute" if muted else "unmute"
        cancelled_jobs = 0
        if muted and self.scheduler is not None:
            for rem in self.list_reminders(task_id=task_id, include_muted=True):
                cancelled_jobs += self.scheduler.cancel_jobs_for_entity(rem["id"])
        self._record_audit(entity="reminder", action=act, entity_id=task_id, surface=surface, summary=f"Reminders {act}d for task {task_id} (task untouched)")
        return {"ok": True, "task_id": task_id, "muted": muted, "affected_reminders": affected, "cancelled_jobs": cancelled_jobs, "task_deleted": False}

    def create_recurrence_rule(
        self,
        *,
        task_id: str | None = None,
        event_id: str | None = None,
        rrule: str,
        next_occurrence_ms: int | None = None,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        self._ensure_schema()
        clean_rule = (rrule or "").strip()
        if not clean_rule:
            return {"ok": False, "error": "rrule is required."}
        now_ms = int(time.time() * 1000)
        rec_id = f"rec-{uuid.uuid4().hex[:10]}"
        row = {
            "id": rec_id,
            "task_id": task_id,
            "event_id": event_id,
            "rrule": clean_rule,
            "timezone": str(self.tz),
            "status": "active",
            "skipped_dates": [],
            "next_occurrence_ms": next_occurrence_ms,
            "created_at_ms": now_ms,
            "updated_at_ms": now_ms,
        }
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_recurrence_rules
                    (id, task_id, event_id, rrule, timezone, status, skipped_dates_json, next_occurrence_ms, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, 'active', '[]', ?, ?, ?)
                    """,
                    (rec_id, task_id, event_id, clean_rule, str(self.tz), next_occurrence_ms, now_ms, now_ms),
                )
                conn.commit()
            finally:
                conn.close()
        self._record_audit(entity="recurrence", action="create", entity_id=rec_id, surface=surface, summary=f"Created recurrence '{clean_rule}'")
        return {"ok": True, "recurrence": row}

    def manage_recurrence(
        self,
        target_id: str,
        *,
        action: str,
        rrule: str | None = None,
        skip_date: str | None = None,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        """Pause, resume, skip an occurrence, or modify future RRULE on an existing recurrence rule."""
        self._ensure_schema()
        act = (action or "").strip().lower()
        if act not in ("pause", "resume", "skip", "modify", "cancel"):
            return {"ok": False, "error": f"Unsupported recurrence action: {act}"}
        now_ms = int(time.time() * 1000)
        with self._local_lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, task_id, event_id, rrule, timezone, status, skipped_dates_json, next_occurrence_ms, created_at_ms FROM pos_recurrence_rules WHERE id = ? OR task_id = ? ORDER BY created_at_ms DESC LIMIT 1",
                    (target_id, target_id),
                ).fetchone()
                if not row:
                    return {"ok": False, "error": f"Recurrence rule for '{target_id}' not found."}
                rec_id, task_id, event_id, cur_rule, tz_str, cur_status, skip_json, next_ms, created_ms = row
                skipped: list[str] = json.loads(skip_json or "[]")
                new_status = cur_status
                new_rule = cur_rule
                new_next_ms = next_ms

                if act == "pause":
                    new_status = "paused"
                elif act == "resume":
                    new_status = "active"
                elif act == "cancel":
                    new_status = "cancelled"
                elif act == "skip":
                    date_tag = (skip_date or datetime.now(self.tz).date().isoformat()).strip()
                    if date_tag not in skipped:
                        skipped.append(date_tag)
                    if new_next_ms:
                        step_days = 1 if "daily" in cur_rule.lower() else (14 if "biweekly" in cur_rule.lower() else 7)
                        new_next_ms = new_next_ms + step_days * 86_400_000
                elif act == "modify":
                    if not (rrule or "").strip():
                        return {"ok": False, "error": "New rrule is required for modify."}
                    new_rule = rrule.strip()

                conn.execute(
                    "UPDATE pos_recurrence_rules SET rrule = ?, status = ?, skipped_dates_json = ?, next_occurrence_ms = ?, updated_at_ms = ? WHERE id = ?",
                    (new_rule, new_status, json.dumps(skipped), new_next_ms, now_ms, rec_id),
                )
                conn.commit()
            finally:
                conn.close()
        self._record_audit(entity="recurrence", action=act, entity_id=rec_id, surface=surface, summary=f"Recurrence {act}: {rec_id} ({new_rule})")
        return {
            "ok": True,
            "recurrence": {
                "id": rec_id,
                "task_id": task_id,
                "event_id": event_id,
                "rrule": new_rule,
                "timezone": tz_str,
                "status": new_status,
                "skipped_dates": skipped,
                "next_occurrence_ms": new_next_ms,
                "created_at_ms": created_ms,
                "updated_at_ms": now_ms,
            },
        }

    async def create_subtask(
        self,
        parent_task_id: str,
        title: str,
        *,
        due_at: str | None = None,
        priority: int = 2,
        surface: str = "aoi_web",
        simulate_db_error: bool = False,
    ) -> dict[str, Any]:
        """Create a subtask in canonical PocketDockRepository and link it atomically in pos_task_relations."""
        self._ensure_schema()
        listed = await self.repo.list_tasks()
        parent = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == parent_task_id), None)
        if not parent:
            return {"ok": False, "error": f"Parent task '{parent_task_id}' not found."}
        clean_title = (title or "").strip()
        if not clean_title:
            return {"ok": False, "error": "Subtask title is required."}

        now_ms = int(time.time() * 1000)
        child_id = str(uuid.uuid4())
        due_ms = _parse_iso_ms(due_at, self.tz)
        child_task = {
            "id": child_id,
            "title": clean_title,
            "notes": f"[parent:{parent_task_id}] [surface:{surface}]",
            "statusName": "TODO",
            "priorityWeight": int(priority or 2),
            "dueAt": due_ms,
            "serializedTags": json.dumps(["friday", "subtask", surface]),
            "sourcePocketItemId": None,
            "createdAt": now_ms,
            "updatedAt": now_ms,
            "completedAt": None,
        }

        # Atomic relation insert (rolls back cleanly if DB write fails before pushing to PocketDock!)
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    "INSERT INTO pos_task_relations (parent_task_id, child_task_id, relation_type, created_at_ms) VALUES (?, ?, 'subtask', ?)",
                    (parent_task_id, child_id, now_ms),
                )
                if simulate_db_error:
                    raise sqlite3.OperationalError("Simulated transaction failure")
                conn.commit()
            except Exception as exc:
                conn.rollback()
                return {"ok": False, "error": f"Subtask relation transaction rolled back: {exc}"}
            finally:
                conn.close()

        res = await self.repo.push_tasks([child_task])
        self._record_audit(entity="task", action="create_subtask", entity_id=child_id, surface=surface, summary=f"Created subtask '{clean_title}' under {parent_task_id}")
        return {"ok": True, "parent_task_id": parent_task_id, "subtask": child_task, **res}

    async def list_subtasks(self, parent_task_id: str) -> dict[str, Any]:
        self._ensure_schema()
        with self._local_lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT child_task_id FROM pos_task_relations WHERE parent_task_id = ? ORDER BY created_at_ms ASC",
                    (parent_task_id,),
                ).fetchall()
            finally:
                conn.close()
        child_ids = [r[0] for r in rows]
        listed = await self.repo.list_tasks()
        by_id = {str(t.get("id") or ""): t for t in listed.get("tasks", [])}
        subtasks = [by_id[cid] for cid in child_ids if cid in by_id]
        return {"ok": True, "parent_task_id": parent_task_id, "subtasks": subtasks, "count": len(subtasks)}

    async def resolve_task_reference(
        self,
        query: str,
        *,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Resolve natural-language task references cleanly: exact match, ambiguous candidates, or not found."""
        listed = await self.repo.list_tasks()
        active = [
            t
            for t in listed.get("tasks", [])
            if "[deleted]" not in str(t.get("notes") or "")
        ]
        q_low = (query or "").strip().lower()
        if re.search(r"\b(yang\s+tadi|task\s+itu|itu|sebelumnya|that\s+one|that\s+task)\b", q_low):
            last_id = self._thread_last_task_id.get(thread_id) if thread_id else None
            if not last_id:
                ctx = self.get_conversation_context(
                    thread_id=thread_id,
                    is_owner_dm=not (thread_id or "").startswith("group:"),
                )
                last_id = ctx.get("last_task_id")
            if last_id:
                found = next((t for t in active if str(t.get("id") or "") == last_id), None)
                if found:
                    return {"ok": True, "status": "resolved", "task": found}

        # Strip reference stop-words to match task titles
        clean_q = re.sub(
            r"\b(jangan|ingetin|gw|gua|aku|soal|task|todo|reminder|itu|lagi|pause|resume|skip|cancel|batalin|hapus|selesaikan|jadwal|rutin)\b",
            " ",
            q_low,
        )
        clean_q = re.sub(r"\s+", " ", clean_q).strip()
        if not clean_q:
            return {"ok": False, "status": "not_found", "error": "No task reference specified."}

        scored: list[tuple[float, dict[str, Any]]] = []
        for t in active:
            title = str(t.get("title") or "")
            t_low = title.lower()
            if clean_q in t_low:
                scored.append((0.95, t))
            else:
                sim = _similarity(clean_q, t_low)
                if sim >= 0.55:
                    scored.append((sim, t))
        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            return {"ok": False, "status": "not_found", "error": f"No task matching '{clean_q}'."}
        if len(scored) >= 2 and (scored[0][0] - scored[1][0]) < 0.12:
            return {
                "ok": False,
                "status": "ambiguous",
                "needs_clarification": True,
                "candidates": [{"id": t["id"], "title": t["title"]} for _, t in scored[:5]],
                "clarification_question": "Ada beberapa task yang mirip: " + ", ".join(f"'{t['title']}'" for _, t in scored[:3]) + ". Yang mana?",
            }
        return {"ok": True, "status": "resolved", "task": scored[0][1]}

    async def batch_task_operation(
        self,
        *,
        action: str,
        task_ids: list[str],
        patch: dict[str, Any] | None = None,
        confirmation_token: str | None = None,
        surface: str = "aoi_web",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Confirmation-protected batch update, completion, or cancellation of tasks."""
        act = (action or "").strip().lower()
        if act not in ("complete", "cancel", "update"):
            return {"ok": False, "error": f"Unsupported batch action: {act}"}
        clean_ids = sorted({str(tid).strip() for tid in (task_ids or []) if str(tid).strip()})
        if not clean_ids:
            return {"ok": False, "error": "At least one task_id is required."}

        if idempotency_key:
            cached = self._idempotency_get(idempotency_key)
            if cached is not None:
                return {**cached, "deduplicated": True}

        listed = await self.repo.list_tasks()
        by_id = {str(t.get("id") or ""): t for t in listed.get("tasks", [])}
        targets = [by_id[tid] for tid in clean_ids if tid in by_id]
        missing = [tid for tid in clean_ids if tid not in by_id]
        if not targets:
            return {"ok": False, "error": "None of the specified task_ids were found.", "missing_ids": missing}

        if not confirmation_token:
            tok, exp_ms = self._issue_confirmation(
                entity="task",
                action=f"batch_{act}",
                target_ids=[str(t["id"]) for t in targets],
                payload={"action": act, "task_ids": [str(t["id"]) for t in targets], "patch": patch or {}},
                risk="moderate",
            )
            return {
                "ok": True,
                "requires_confirmation": True,
                "confirmation_token": tok,
                "confirmation_expires_at_ms": exp_ms,
                "target_ids": [str(t["id"]) for t in targets],
                "missing_ids": missing,
                "summary": f"Konfirmasi batch {act} untuk {len(targets)} task?",
            }

        tok_res = self._consume_confirmation(
            token=confirmation_token,
            entity="task",
            action=f"batch_{act}",
            target_ids=[str(t["id"]) for t in targets],
        )
        if not tok_res.get("ok"):
            return {"ok": False, "error": tok_res.get("error") or "Invalid confirmation token"}

        now_ms = int(time.time() * 1000)
        updates: list[dict[str, Any]] = []
        p = patch or {}
        for t in targets:
            u = {**t, "updatedAt": now_ms}
            if act == "complete":
                u["statusName"] = "DONE"
                u["completedAt"] = now_ms
            elif act == "cancel":
                u["statusName"] = "CANCELLED"
                u["notes"] = f"{t.get('notes') or ''} [cancelled]".strip()
            elif act == "update":
                if "priority" in p or "priorityWeight" in p:
                    u["priorityWeight"] = int(p.get("priority") or p.get("priorityWeight") or 2)
                if "due_at" in p or "dueAt" in p:
                    u["dueAt"] = _parse_iso_ms(p.get("due_at") or p.get("dueAt"), self.tz)
                if p.get("status"):
                    u["statusName"] = str(p["status"]).upper()
            updates.append(u)

        res = await self.repo.push_tasks(updates)
        self._record_audit(
            entity="task",
            action=f"batch_{act}",
            entity_id=f"batch:{len(updates)}",
            surface=surface,
            risk="moderate",
            summary=f"Batch {act} applied to {len(updates)} tasks",
        )
        out = {
            "ok": True,
            "action": f"batch_{act}",
            "updated_count": len(updates),
            "missing_ids": missing,
            "tasks": updates,
            **res,
        }
        if idempotency_key:
            self._idempotency_record(idempotency_key, f"batch_{act}", out)
        return out

    # ── Phase 4: Persistent Cross-Channel Context, Entity Linking & Memory ───

    def update_conversation_context(
        self,
        *,
        thread_id: str | None = None,
        owner_id: str = "owner",
        is_owner_dm: bool = True,
        last_task_id: str | None = None,
        last_event_id: str | None = None,
        last_project_id: str | None = None,
        channel: str = "aoi_web",
        entity_refs: list[dict[str, Any]] | None = None,
    ) -> None:
        """Persist short-term conversational context; owner DMs share continuity across channels while groups stay isolated."""
        self._ensure_schema()
        now_ms = int(time.time() * 1000)
        scopes: list[str] = []
        if thread_id:
            scopes.append(f"thread:{thread_id}")
        if is_owner_dm:
            scopes.append(f"owner_dm:{owner_id}")
        if not scopes:
            return
        with self._local_lock:
            conn = self._connect()
            try:
                for sk in scopes:
                    prev = conn.execute(
                        "SELECT last_task_id, last_event_id, last_project_id, entity_refs_json FROM pos_conversation_context WHERE scope_key = ?",
                        (sk,),
                    ).fetchone()
                    p_task = last_task_id or (prev[0] if prev else None)
                    p_ev = last_event_id or (prev[1] if prev else None)
                    p_proj = last_project_id or (prev[2] if prev else None)
                    p_refs = json.dumps(entity_refs, ensure_ascii=False) if entity_refs is not None else (prev[3] if prev else "[]")
                    conn.execute(
                        """
                        INSERT INTO pos_conversation_context
                        (scope_key, owner_id, last_task_id, last_event_id, last_project_id, last_channel, entity_refs_json, updated_at_ms)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(scope_key) DO UPDATE SET
                            last_task_id = excluded.last_task_id,
                            last_event_id = excluded.last_event_id,
                            last_project_id = excluded.last_project_id,
                            last_channel = excluded.last_channel,
                            entity_refs_json = excluded.entity_refs_json,
                            updated_at_ms = excluded.updated_at_ms
                        """,
                        (sk, owner_id, p_task, p_ev, p_proj, channel, p_refs, now_ms),
                    )
                conn.commit()
            finally:
                conn.close()

    def get_conversation_context(
        self,
        *,
        thread_id: str | None = None,
        owner_id: str = "owner",
        is_owner_dm: bool = True,
    ) -> dict[str, Any]:
        """Read thread-specific context first, falling back to owner-only cross-channel DM context (never leaking into groups)."""
        self._ensure_schema()
        keys = [f"thread:{thread_id}"] if thread_id else []
        if is_owner_dm:
            keys.append(f"owner_dm:{owner_id}")
        with self._local_lock:
            conn = self._connect()
            try:
                for sk in keys:
                    row = conn.execute(
                        "SELECT scope_key, owner_id, last_task_id, last_event_id, last_project_id, last_channel, entity_refs_json, updated_at_ms FROM pos_conversation_context WHERE scope_key = ?",
                        (sk,),
                    ).fetchone()
                    if row:
                        return {
                            "scope_key": row[0],
                            "owner_id": row[1],
                            "last_task_id": row[2],
                            "last_event_id": row[3],
                            "last_project_id": row[4],
                            "last_channel": row[5],
                            "entity_refs": json.loads(row[6] or "[]"),
                            "updated_at_ms": row[7],
                        }
            finally:
                conn.close()
        return {}

    def resolve_project_links(self, text: str) -> list[dict[str, Any]]:
        """Link incoming text to existing canonical PersonalOSEngine projects without creating duplicates."""
        if not self.pos or not hasattr(self.pos, "list_projects"):
            return []
        low = (text or "").lower()
        if not low:
            return []
        matches: list[dict[str, Any]] = []
        for proj in self.pos.list_projects():
            if str(proj.get("status") or "").lower() == "deleted":
                continue
            name = str(proj.get("name") or "").strip()
            if name and len(name) >= 2 and re.search(rf"\b{re.escape(name.lower())}\b", low):
                matches.append({"entity_type": "project", "id": str(proj.get("id") or ""), "name": name})
        return matches

    def record_memory(
        self,
        *,
        category: str,
        content: str,
        provenance: str = "user_explicit",
        confidence: float = 0.92,
        owner_id: str = "owner",
        source_channel: str = "aoi_web",
        source_message_id: str | None = None,
        entity_tags: list[str] | None = None,
        ttl_seconds: int | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """
        Selective provenance-aware memory write-back.
        Valid provenance: user_explicit | system_inferred | temporary | historical.
        Rejects storing ephemeral raw tasks as durable facts unless explicitly categorized.
        """
        self._ensure_schema()
        if provenance not in ("user_explicit", "system_inferred", "temporary", "historical"):
            return {"ok": False, "error": f"Invalid provenance: {provenance}"}
        clean = (content or "").strip()
        if not clean:
            return {"ok": False, "error": "Memory content is required."}
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        exp_ms = (ts + ttl_seconds * 1000) if ttl_seconds else None
        mid = f"mem-{uuid.uuid4().hex[:10]}"
        tags = sorted({str(t).strip().lower() for t in (entity_tags or []) if str(t).strip()})
        # Clamp inferred confidence so uncertain inferences are never treated as confirmed facts
        eff_conf = min(0.75, float(confidence)) if provenance == "system_inferred" else max(0.0, min(1.0, float(confidence)))
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_memory_entries
                    (id, owner_id, category, content, provenance, confidence, status, superseded_by_id, source_channel, source_message_id, entity_tags_json, expires_at_ms, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (mid, owner_id, category, clean, provenance, eff_conf, source_channel, source_message_id, json.dumps(tags), exp_ms, ts, ts),
                )
                conn.commit()
            finally:
                conn.close()
        self._record_audit(entity="memory", action="record", entity_id=mid, surface=source_channel, summary=f"Recorded {provenance} memory ({category})")
        return {
            "ok": True,
            "memory": {
                "id": mid,
                "owner_id": owner_id,
                "category": category,
                "content": clean,
                "provenance": provenance,
                "confidence": eff_conf,
                "status": "active",
                "source_channel": source_channel,
                "entity_tags": tags,
                "expires_at_ms": exp_ms,
                "created_at_ms": ts,
            },
        }

    def retrieve_memories(
        self,
        query: str,
        *,
        owner_id: str = "owner",
        include_superseded: bool = False,
        limit: int = 8,
        now_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        """Rank active, non-expired memories by lexical relevance, provenance confidence, and recency."""
        self._ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        q_tokens = {w for w in re.findall(r"[a-z0-9]+", (query or "").lower()) if len(w) >= 2}
        with self._local_lock:
            conn = self._connect()
            try:
                sql = """
                    SELECT id, owner_id, category, content, provenance, confidence, status, superseded_by_id, source_channel, entity_tags_json, expires_at_ms, created_at_ms, updated_at_ms
                    FROM pos_memory_entries
                    WHERE owner_id = ?
                """
                params: list[Any] = [owner_id]
                if not include_superseded:
                    sql += " AND status = 'active' AND (expires_at_ms IS NULL OR expires_at_ms > ?)"
                    params.append(ts)
                rows = conn.execute(sql, params).fetchall()
            finally:
                conn.close()

        scored: list[tuple[float, dict[str, Any]]] = []
        for r in rows:
            content = str(r[3])
            tags = json.loads(r[9] or "[]")
            hay_tokens = set(re.findall(r"[a-z0-9]+", (content + " " + " ".join(tags)).lower()))
            overlap = len(q_tokens & hay_tokens) / max(1, len(q_tokens)) if q_tokens else 0.5
            prov_weight = 1.0 if r[4] == "user_explicit" else (0.75 if r[4] == "temporary" else 0.6)
            age_days = max(0.0, (ts - int(r[12])) / 86_400_000.0)
            recency = 1.0 / (1.0 + age_days * 0.05)
            score = round(overlap * 0.55 + float(r[5]) * prov_weight * 0.30 + recency * 0.15, 4)
            if not q_tokens or overlap > 0:
                scored.append(
                    (
                        score,
                        {
                            "id": r[0],
                            "category": r[2],
                            "content": content,
                            "provenance": r[4],
                            "confidence": r[5],
                            "status": r[6],
                            "superseded_by_id": r[7],
                            "source_channel": r[8],
                            "entity_tags": tags,
                            "score": score,
                        },
                    )
                )
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def correct_memory(
        self,
        old_memory_id: str,
        *,
        new_content: str,
        source_channel: str = "aoi_web",
        owner_id: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Supersede an outdated/wrong memory with a new user_explicit entry while preserving provenance history."""
        self._ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._local_lock:
            conn = self._connect()
            try:
                old = conn.execute(
                    "SELECT category, entity_tags_json FROM pos_memory_entries WHERE id = ? AND owner_id = ?",
                    (old_memory_id, owner_id),
                ).fetchone()
            finally:
                conn.close()
        if not old:
            return {"ok": False, "error": f"Memory '{old_memory_id}' not found."}
        created = self.record_memory(
            category=str(old[0]),
            content=new_content,
            provenance="user_explicit",
            confidence=0.98,
            owner_id=owner_id,
            source_channel=source_channel,
            entity_tags=json.loads(old[1] or "[]"),
            now_ms=ts,
        )
        new_id = created["memory"]["id"]
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE pos_memory_entries SET status = 'superseded', superseded_by_id = ?, updated_at_ms = ? WHERE id = ?",
                    (new_id, ts, old_memory_id),
                )
                conn.commit()
            finally:
                conn.close()
        self._record_audit(entity="memory", action="correct", entity_id=old_memory_id, surface=source_channel, summary=f"Superseded {old_memory_id} -> {new_id}")
        return {"ok": True, "superseded_id": old_memory_id, "new_memory": created["memory"]}

    # ── Phase 5: Calendar Free-Time, Time Blocking, Note-to-Task & Finance ───

    def find_free_slots(
        self,
        *,
        target_date: str,
        duration_min: int = 60,
        work_start_hour: int = 8,
        work_end_hour: int = 21,
    ) -> dict[str, Any]:
        """Compute contiguous non-conflicting free slots on `target_date` from canonical pos_calendar_events."""
        self._ensure_schema()
        day_dt = datetime.fromisoformat(f"{target_date}T00:00:00").replace(tzinfo=self.tz)
        win_start = int(day_dt.replace(hour=work_start_hour, minute=0).astimezone(timezone.utc).timestamp() * 1000)
        win_end = int(day_dt.replace(hour=work_end_hour, minute=0).astimezone(timezone.utc).timestamp() * 1000)
        min_ms = max(15, int(duration_min)) * 60_000

        events = self._list_calendar_events(include_cancelled=False)
        busy: list[tuple[int, int]] = []
        for ev in events:
            s_ms = int(ev.get("start_ms") or 0)
            e_ms = int(ev.get("end_ms") or 0)
            if e_ms > win_start and s_ms < win_end:
                busy.append((max(win_start, s_ms), min(win_end, e_ms)))
        busy.sort(key=lambda x: x[0])

        merged: list[tuple[int, int]] = []
        for s_ms, e_ms in busy:
            if not merged or s_ms > merged[-1][1]:
                merged.append((s_ms, e_ms))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e_ms))

        free_slots: list[dict[str, Any]] = []
        cursor = win_start
        for s_ms, e_ms in merged:
            if s_ms - cursor >= min_ms:
                s_loc = datetime.fromtimestamp(cursor / 1000, tz=timezone.utc).astimezone(self.tz)
                e_loc = datetime.fromtimestamp(s_ms / 1000, tz=timezone.utc).astimezone(self.tz)
                free_slots.append(
                    {
                        "start_at": s_loc.isoformat(),
                        "end_at": e_loc.isoformat(),
                        "label": f"{s_loc.strftime('%H:%M')}–{e_loc.strftime('%H:%M')}",
                        "duration_min": int((s_ms - cursor) // 60_000),
                    }
                )
            cursor = max(cursor, e_ms)
        if win_end - cursor >= min_ms:
            s_loc = datetime.fromtimestamp(cursor / 1000, tz=timezone.utc).astimezone(self.tz)
            e_loc = datetime.fromtimestamp(win_end / 1000, tz=timezone.utc).astimezone(self.tz)
            free_slots.append(
                {
                    "start_at": s_loc.isoformat(),
                    "end_at": e_loc.isoformat(),
                    "label": f"{s_loc.strftime('%H:%M')}–{e_loc.strftime('%H:%M')}",
                    "duration_min": int((win_end - cursor) // 60_000),
                }
            )

        summary = (
            f"{target_date}: ada {len(free_slots)} slot kosong >= {duration_min} menit ("
            + ", ".join(s["label"] for s in free_slots[:4])
            + ")."
            if free_slots
            else f"{target_date}: tidak ada slot kosong >= {duration_min} menit antara {work_start_hour:02d}:00–{work_end_hour:02d}:00."
        )
        return {"ok": True, "date": target_date, "duration_min": duration_min, "free_slots": free_slots, "summary": summary}

    def create_time_block(
        self,
        *,
        title: str,
        target_date: str,
        duration_min: int = 60,
        surface: str = "aoi_web",
    ) -> dict[str, Any]:
        """Automatically schedule a non-conflicting calendar time block in the earliest free slot."""
        avail = self.find_free_slots(target_date=target_date, duration_min=duration_min)
        if not avail["free_slots"]:
            return {"ok": False, "error": f"No free slot >= {duration_min}m available on {target_date}."}
        chosen = avail["free_slots"][0]
        return self.create_calendar_event(
            title=title,
            start_iso=chosen["start_at"],
            duration_min=duration_min,
            notes="[time_block]",
            surface=surface,
        )

    async def build_weekly_agenda(self, *, start_date: str | None = None) -> dict[str, Any]:
        """Build a 7-day agenda combining canonical calendar events and open PocketDock deadlines."""
        base_dt = (
            datetime.fromisoformat(f"{start_date}T00:00:00").replace(tzinfo=self.tz)
            if start_date
            else datetime.now(self.tz).replace(hour=0, minute=0, second=0, microsecond=0)
        )
        days = [(base_dt + timedelta(days=i)).date().isoformat() for i in range(7)]
        by_day: dict[str, dict[str, list[dict[str, Any]]]] = {d: {"events": [], "tasks": []} for d in days}

        for ev in self._list_calendar_events(include_cancelled=False):
            d_str = str(ev.get("start_at") or "")[:10]
            if d_str in by_day:
                by_day[d_str]["events"].append(ev)

        listed = await self.repo.list_tasks()
        for t in listed.get("tasks", []):
            if str(t.get("statusName") or "").upper() in ("DONE", "CANCELLED") or not t.get("dueAt"):
                continue
            d_str = datetime.fromtimestamp(int(t["dueAt"]) / 1000, tz=timezone.utc).astimezone(self.tz).date().isoformat()
            if d_str in by_day:
                by_day[d_str]["tasks"].append(t)

        return {"ok": True, "start_date": days[0], "end_date": days[-1], "days": by_day}

    async def convert_note_to_task(
        self,
        note_id: int,
        *,
        due_at: str | None = None,
        surface: str = "aoi_web",
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        """Convert an existing SecondBrainStore note/idea into a linked PocketDock task without deleting the note."""
        if self.brain is None:
            return {"ok": False, "error": "SecondBrainStore is unavailable."}
        note = self.brain.get_note(int(note_id))
        if not note:
            return {"ok": False, "error": f"Note #{note_id} not found."}
        title = str(note.get("title") or "Follow up note").strip()
        res = await self.execute_crud(
            entity="task",
            action="create",
            data={
                "title": title,
                "notes": f"[note:{note_id}] {str(note.get('content') or '')[:240]}".strip(),
                "due_at": due_at,
                "tags": ["friday", "from_note", surface],
            },
            surface=surface,
            thread_id=thread_id,
        )
        if res.get("ok"):
            self._record_audit(entity="note", action="convert_to_task", entity_id=str(note_id), surface=surface, summary=f"Converted note #{note_id} -> task '{title}'")
        return {**res, "source_note_id": int(note_id)}

    def record_transactions(
        self,
        items: list[dict[str, Any]],
        *,
        confirmation_token: str | None = None,
        surface: str = "aoi_web",
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Confirmation-gated, idempotent opt-in personal finance transaction recording."""
        self._ensure_schema()
        clean_items = [
            {
                "title": str(x.get("title") or "").strip(),
                "amount": float(x.get("amount") or 0),
                "currency": str(x.get("currency") or "IDR").upper(),
                "direction": "income" if str(x.get("direction") or "").lower() == "income" else "expense",
                "category": str(x.get("category") or "general").lower(),
            }
            for x in (items or [])
            if str(x.get("title") or "").strip() and float(x.get("amount") or 0) > 0
        ]
        if not clean_items:
            return {"ok": False, "error": "At least one valid transaction with positive amount is required."}

        if idempotency_key:
            cached = self._idempotency_get(idempotency_key)
            if cached is not None:
                return {**cached, "deduplicated": True}

        target_ids = [f"{i['direction']}:{i['title']}:{i['amount']}" for i in clean_items]
        if not confirmation_token:
            tok, exp_ms = self._issue_confirmation(
                entity="transaction",
                action="record",
                target_ids=target_ids,
                payload={"items": clean_items, "idempotency_key": idempotency_key},
                risk="moderate",
            )
            preview = ", ".join(f"{i['title']} ({i['amount']:,.0f} {i['currency']})" for i in clean_items)
            return {
                "ok": True,
                "requires_confirmation": True,
                "confirmation_token": tok,
                "confirmation_expires_at_ms": exp_ms,
                "transactions_preview": clean_items,
                "summary": f"Konfirmasi catat {len(clean_items)} transaksi: {preview}?",
            }

        tok_res = self._consume_confirmation(
            token=confirmation_token,
            entity="transaction",
            action="record",
            target_ids=target_ids,
        )
        if not tok_res.get("ok"):
            return {"ok": False, "error": tok_res.get("error") or "Invalid confirmation token"}

        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        saved: list[dict[str, Any]] = []
        with self._local_lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                for item in clean_items:
                    tx_id = f"tx-{uuid.uuid4().hex[:10]}"
                    conn.execute(
                        """
                        INSERT INTO pos_transactions
                        (id, title, amount, currency, direction, category, occurred_at_ms, source_channel, idempotency_key, created_at_ms)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (tx_id, item["title"], item["amount"], item["currency"], item["direction"], item["category"], ts, surface, idempotency_key, ts),
                    )
                    saved.append({"id": tx_id, **item, "occurred_at_ms": ts})
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        self._record_audit(entity="transaction", action="record", entity_id=f"tx:{len(saved)}", surface=surface, risk="moderate", summary=f"Recorded {len(saved)} financial transactions")
        out = {
            "ok": True,
            "recorded_count": len(saved),
            "transactions": saved,
            "summary": f"Tercatat {len(saved)} transaksi keuangan.",
        }
        if idempotency_key:
            self._idempotency_record(idempotency_key, "transaction.record", out)
        return out

    def get_spending_summary(
        self,
        *,
        days: int = 30,
        currency: str = "IDR",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self._ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        since_ms = ts - max(1, int(days)) * 86_400_000
        with self._local_lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT amount, direction, category FROM pos_transactions WHERE currency = ? AND occurred_at_ms >= ?",
                    (currency.upper(), since_ms),
                ).fetchall()
            finally:
                conn.close()
        total_expense = 0.0
        total_income = 0.0
        by_category: dict[str, float] = {}
        for amt, direction, cat in rows:
            val = float(amt)
            if direction == "income":
                total_income += val
            else:
                total_expense += val
                by_category[str(cat)] = round(by_category.get(str(cat), 0.0) + val, 2)
        return {
            "ok": True,
            "currency": currency.upper(),
            "days": days,
            "total_expense": round(total_expense, 2),
            "total_income": round(total_income, 2),
            "net": round(total_income - total_expense, 2),
            "expense_by_category": by_category,
            "count": len(rows),
        }

    # ── Unified Structured Full-CRUD Entrypoint ───────────────────────────────

    async def execute_crud(
        self,
        *,
        entity: str,
        action: str,
        data: dict[str, Any] | None = None,
        entity_id: str | None = None,
        confirmation_token: str | None = None,
        confirmed: bool = False,
        surface: str = "aoi_web",
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        ent = (entity or "").strip().lower()
        act = (action or "").strip().lower()
        payload = data or {}
        tok = (confirmation_token or payload.get("confirmation_token") or "").strip() or None

        # Reject bare `confirmed=True` without a bound single-use confirmation_token on destructive ops!
        if act in ("delete", "permanent_delete", "bulk_delete"):
            if not entity_id:
                return {"ok": False, "error": f"entity_id is required to delete {ent}."}
            target_ids = [str(entity_id)]
            if not tok:
                # Inspect entity existence & dependents before issuing confirmation preview
                extra_preview: dict[str, Any] = {}
                if ent == "project" and self.pos:
                    proj = self.pos.get_project(entity_id)
                    if not proj:
                        return {"ok": False, "error": f"Project '{entity_id}' not found."}
                    goals = [g for g in self.pos.list_goals() if str(g.get("linked_project_id") or "") == entity_id]
                    extra_preview = {"project_name": proj.get("name"), "dependent_goals": len(goals)}
                token, exp_ms = self._issue_confirmation(
                    entity=ent,
                    action=act,
                    target_ids=target_ids,
                    payload={"entity_id": entity_id, "data": payload},
                    risk="high",
                )
                return {
                    "ok": True,
                    "requires_confirmation": True,
                    "confirmation_token": token,
                    "confirmation_expires_at_ms": exp_ms,
                    "risk": "high",
                    "entity": ent,
                    "action": act,
                    "entity_id": entity_id,
                    "target_ids": target_ids,
                    **extra_preview,
                    "summary": f"Konfirmasi diperlukan sebelum menghapus {ent} ({entity_id}).",
                }
            verdict = self._consume_confirmation(token=tok, entity=ent, action=act, target_ids=target_ids)
            if not verdict["ok"]:
                return verdict

        # ── TASKS ─────────────────────────────────────────────────────────────
        if ent in ("task", "todo", "reminder"):
            if act == "find_duplicates":
                dups = await self.find_duplicate_tasks()
                return {"ok": True, "duplicates": dups, "count": len(dups)}
            if act == "merge":
                return await self.merge_duplicate_tasks(
                    primary_id=payload.get("primary_id") or entity_id,
                    duplicate_id=payload.get("duplicate_id"),
                    confirmation_token=tok,
                    surface=surface,
                )
            if act == "bulk_archive_completed":
                return await self.bulk_archive_completed_tasks(confirmation_token=tok, surface=surface)
            if act == "breakdown":
                return self.propose_task_breakdown(str(payload.get("title") or payload.get("objective") or ""))
            if act == "commit_breakdown":
                obj = str(payload.get("objective") or "").strip()
                steps = payload.get("steps") if isinstance(payload.get("steps"), list) else []
                verdict = self._consume_confirmation(token=tok, entity="task", action="commit_breakdown", target_ids=[_norm_key(obj)])
                if not verdict["ok"]:
                    return verdict
                now_ms = int(time.time() * 1000)
                new_tasks = [
                    {
                        "id": str(uuid.uuid4()),
                        "title": str(s).strip(),
                        "notes": f"[breakdown:{obj}] [surface:{surface}]",
                        "statusName": "TODO",
                        "priorityWeight": 2,
                        "dueAt": None,
                        "serializedTags": json.dumps(["friday", "breakdown", surface]),
                        "sourcePocketItemId": None,
                        "createdAt": now_ms,
                        "updatedAt": now_ms,
                        "completedAt": None,
                    }
                    for s in steps
                    if str(s).strip()
                ]
                res = await self.repo.push_tasks(new_tasks)
                self._record_audit(entity="task", action="commit_breakdown", entity_id=obj[:40], surface=surface, risk="moderate", summary=f"Created {len(new_tasks)} subtasks for '{obj}'")
                return {"ok": True, "created_count": len(new_tasks), "tasks": new_tasks, **res}
            if act == "snooze":
                return await self.tasks_svc.snooze_task(entity_id or str(payload.get("id") or ""), minutes=int(payload.get("minutes") or 15))
            if act == "list":
                return {"ok": True, **(await self.repo.list_tasks())}
            if act == "get":
                tid = entity_id or str(payload.get("id") or "")
                listed = await self.repo.list_tasks()
                found = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == tid), None)
                return {"ok": True, "task": found} if found else {"ok": False, "error": f"Task '{tid}' not found."}
            if act == "create":
                if act == "create":
                    idemp_key = str(payload.get("idempotency_key") or "").strip()
                    if idemp_key:
                        cached = self._idempotency_get(idemp_key)
                        if cached is not None:
                            return {**cached, "deduplicated": True}
                raw_txt = str(payload.get("text") or "").strip()
                if raw_txt:
                    return await self.tasks_svc.execute_natural_language(raw_txt, thread_id=thread_id, client_surface=surface)
                title = str(payload.get("title") or "").strip()
                if not title:
                    return {"ok": False, "error": "Task title is required."}
                now_ms = int(time.time() * 1000)
                due_ms = _parse_iso_ms(payload.get("due_at") or payload.get("dueAt"), self.tz)
                new_t = {
                    "id": str(uuid.uuid4()),
                    "title": title,
                    "notes": str(payload.get("notes") or "") or None,
                    "statusName": str(payload.get("status") or "TODO").upper(),
                    "priorityWeight": int(payload.get("priority") or payload.get("priorityWeight") or 2),
                    "dueAt": due_ms,
                    "serializedTags": json.dumps(payload.get("tags") or ["friday", surface]),
                    "sourcePocketItemId": None,
                    "createdAt": now_ms,
                    "updatedAt": now_ms,
                    "completedAt": None,
                }
                res = await self.repo.push_tasks([new_t])
                if thread_id:
                    self._thread_last_task_id[thread_id] = new_t["id"]
                proj_links = self.resolve_project_links(title)
                self.update_conversation_context(
                    thread_id=thread_id,
                    is_owner_dm=not (thread_id or "").startswith("group:"),
                    last_task_id=new_t["id"],
                    last_project_id=proj_links[0]["id"] if proj_links else None,
                    channel=surface,
                    entity_refs=proj_links,
                )
                conflicts: list[dict[str, Any]] = []
                synced_rem = None
                if due_ms:
                    day_str = datetime.fromtimestamp(due_ms / 1000, tz=timezone.utc).astimezone(self.tz).date().isoformat()
                    conflicts = self.detect_schedule_conflicts(target_date=day_str).get("conflicts", [])
                    if self.reminders is not None:
                        synced_rem = self.reminders.sync_task_reminder(
                            task_id=new_t["id"],
                            title=title,
                            scheduled_at_ms=due_ms,
                            rrule=payload.get("recurrence"),
                            source_interface=surface,
                        )
                self._record_audit(entity="task", action="create", entity_id=new_t["id"], surface=surface, summary=f"Created task '{title}'")
                out = {"ok": True, "task": new_t, "reminder": synced_rem, "entity_links": proj_links, "schedule_conflicts": conflicts, **res}
                idemp_key = str(payload.get("idempotency_key") or "").strip()
                if idemp_key:
                    self._idempotency_record(idemp_key, "task.create", out)
                return out
            if act in ("update", "complete", "archive", "cancel"):
                tid = entity_id or str(payload.get("id") or "")
                listed = await self.repo.list_tasks()
                target = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == tid), None)
                if not target:
                    return {"ok": False, "error": f"Task '{tid}' not found."}
                now_ms = int(time.time() * 1000)
                updated = {**target, "updatedAt": now_ms}
                if act == "complete":
                    updated["statusName"] = "DONE"
                    updated["completedAt"] = now_ms
                elif act == "cancel":
                    updated["statusName"] = "CANCELLED"
                    updated["notes"] = f"{target.get('notes') or ''} [cancelled]".strip()
                elif act == "archive":
                    updated["statusName"] = "DONE"
                    updated["notes"] = f"{target.get('notes') or ''} [archived]".strip()
                    updated["completedAt"] = target.get("completedAt") or now_ms
                else:
                    if payload.get("title"):
                        updated["title"] = str(payload["title"]).strip()
                    if "notes" in payload:
                        updated["notes"] = str(payload["notes"])
                    if "priority" in payload or "priorityWeight" in payload:
                        updated["priorityWeight"] = int(payload.get("priority") or payload.get("priorityWeight") or 2)
                    if "due_at" in payload or "dueAt" in payload:
                        updated["dueAt"] = _parse_iso_ms(payload.get("due_at") or payload.get("dueAt"), self.tz)
                    if payload.get("status"):
                        updated["statusName"] = str(payload["status"]).upper()
                res = await self.repo.push_tasks([updated])
                if self.reminders is not None:
                    if act in ("complete", "cancel", "archive"):
                        self.reminders.cancel_reminders_for_task(tid, source_interface=surface)
                    elif updated.get("dueAt"):
                        self.reminders.sync_task_reminder(
                            task_id=tid,
                            title=str(updated.get("title") or "Reminder"),
                            scheduled_at_ms=int(updated["dueAt"]),
                            source_interface=surface,
                        )
                self._record_audit(entity="task", action=act, entity_id=tid, surface=surface, summary=f"Task {act}: '{updated.get('title')}'")
                return {"ok": True, "task": updated, **res}
            if act == "restore":
                return await self.restore_task(entity_id or str(payload.get("id") or ""), surface=surface)
            if act == "delete" and entity_id:
                listed = await self.repo.list_tasks()
                target = next((t for t in listed.get("tasks", []) if str(t.get("id") or "") == entity_id), None)
                if not target:
                    return {"ok": False, "error": "Task not found"}
                now_ms = int(time.time() * 1000)
                updated = {**target, "statusName": "DONE", "notes": f"{target.get('notes') or ''} [deleted]".strip(), "updatedAt": now_ms, "completedAt": now_ms}
                res = await self.repo.push_tasks([updated])
                if self.reminders is not None:
                    self.reminders.cancel_reminders_for_task(entity_id, source_interface=surface)
                self._record_audit(entity="task", action="delete", entity_id=entity_id, surface=surface, risk="high", summary=f"Deleted task '{target.get('title')}'")
                return {"ok": True, "task": updated, **res}

        # ── INBOX ─────────────────────────────────────────────────────────────
        if ent == "inbox":
            if act in ("capture", "create"):
                content = str(payload.get("content") or payload.get("text") or "").strip()
                if not content:
                    return {"ok": False, "error": "content is required"}
                item = self.pos.capture_content_item(content=content, source_channel=surface)
                self._record_audit(entity="inbox", action="capture", entity_id=str(item.get("id") or ""), surface=surface, summary=f"Captured inbox item: {content[:48]}")
                return {"ok": True, "item": item, "summary": f"Tersimpan di Capture Inbox: \"{content[:60]}\"."}
            if act == "get" and entity_id:
                item = self.pos.get_inbox_item(entity_id)
                return {"ok": True, "item": item} if item else {"ok": False, "error": "Inbox item not found"}
            if act == "list":
                return {"ok": True, "items": self.pos.list_content_inbox_items(limit=int(payload.get("limit") or 30))}
            if act in ("update", "archive", "restore", "delete") and entity_id:
                item = self.pos.get_inbox_item(entity_id)
                if not item:
                    return {"ok": False, "error": "Inbox item not found"}
                new_status = "archived" if act == "archive" else ("new" if act == "restore" else ("deleted" if act == "delete" else str(payload.get("status") or item.get("status") or "new")))
                new_raw = str(payload.get("content") or item.get("raw_content") or "")
                with self._local_lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE universal_inbox SET status = ?, raw_content = ? WHERE id = ?",
                            (new_status, new_raw, entity_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                self._record_audit(entity="inbox", action=act, entity_id=entity_id, surface=surface, risk="high" if act == "delete" else "low", summary=f"Inbox {act}: {entity_id}")
                return {"ok": True, "item": self.pos.get_inbox_item(entity_id)}
            if act == "convert_to_todo" and entity_id:
                item = self.pos.get_inbox_item(entity_id)
                if not item:
                    return {"ok": False, "error": "Inbox item not found"}
                created = await self.tasks_svc.execute_natural_language(
                    f"catetin {item.get('raw_content') or item.get('title') or ''}",
                    thread_id=thread_id,
                    client_surface=surface,
                )
                with self._local_lock:
                    conn = self._connect()
                    try:
                        conn.execute("UPDATE universal_inbox SET status = 'converted' WHERE id = ?", (entity_id,))
                        conn.commit()
                    finally:
                        conn.close()
                self._record_audit(entity="inbox", action="convert_to_todo", entity_id=entity_id, surface=surface, summary=f"Converted inbox item {entity_id} to task")
                return {"ok": True, "converted_from": entity_id, "task_result": created}

        # ── NOTES (SecondBrainStore) ──────────────────────────────────────────
        if ent == "note" and self.brain is not None:
            if act == "create":
                idemp_key = str(payload.get("idempotency_key") or "").strip()
                if idemp_key:
                    cached_n = self._idempotency_get(idemp_key)
                    if cached_n is not None:
                        return {**cached_n, "deduplicated": True}
                title = str(payload.get("title") or "Quick Note").strip()
                content = str(payload.get("content") or title).strip()
                tags = payload.get("tags") if isinstance(payload.get("tags"), list) else [surface]
                # Duplicate note prevention: reuse existing note when normalized content already matches
                norm_body = _norm_key(content)
                norm_title = _norm_key(title)
                try:
                    existing_notes = self.brain.list_notes(query=title[:60], limit=12) or []
                except Exception:
                    existing_notes = []
                for ex in existing_notes:
                    if not isinstance(ex, dict):
                        continue
                    ex_content = _norm_key(str(ex.get("content") or ex.get("excerpt") or ""))
                    ex_title = _norm_key(str(ex.get("title") or ""))
                    if (norm_body and ex_content == norm_body) or (
                        norm_title and ex_title == norm_title and norm_body and ex_content and _similarity(content, str(ex.get("content") or "")) >= 0.92
                    ):
                        dup_out = {
                            "ok": True,
                            "note": ex,
                            "deduplicated": True,
                            "summary": f"Already saved that note: \"{ex.get('title') or title}\".",
                        }
                        if idemp_key:
                            self._idempotency_record(idemp_key, "note_create", dup_out)
                        return dup_out
                note_key = str(payload.get("note_key") or f"pos-note-{uuid.uuid4().hex[:10]}")
                saved = self.brain.upsert_note(
                    note_key=note_key,
                    source_type="friday_pos",
                    title=title,
                    folder_label=str(payload.get("folder") or "personal_os"),
                    file_path=f"personal_os/{note_key}.md",
                    content=content,
                    extra_tags=[str(t) for t in tags],
                )
                self._record_audit(entity="note", action="create", entity_id=str(saved.get("id") or ""), surface=surface, summary=f"Saved note '{title}'")
                note_out = {"ok": True, "note": saved, "deduplicated": False, "summary": f"Saved note: \"{title}\"."}
                if idemp_key:
                    self._idempotency_record(idemp_key, "note_create", note_out)
                return note_out
            if act == "get" and entity_id:
                note = self.brain.get_note(int(entity_id))
                return {"ok": True, "note": note} if note else {"ok": False, "error": f"Note #{entity_id} not found."}
            if act == "list":
                return {"ok": True, "notes": self.brain.list_notes(query=str(payload.get("query") or ""), limit=int(payload.get("limit") or 20))}
            if act in ("update", "archive", "restore") and entity_id:
                existing_n = self.brain.get_note(int(entity_id))
                if not existing_n:
                    return {"ok": False, "error": f"Note #{entity_id} not found."}
                tags = list(existing_n.get("tags") or [])
                if act == "archive" and "archived" not in tags:
                    tags.append("archived")
                elif act == "restore":
                    tags = [t for t in tags if t != "archived"]
                elif isinstance(payload.get("tags"), list):
                    tags = [str(t) for t in payload["tags"]]
                saved = self.brain.upsert_note(
                    note_key=str(existing_n["note_key"]),
                    source_type=str(existing_n.get("source_type") or "friday_pos"),
                    title=str(payload.get("title") or existing_n.get("title") or "Untitled").strip(),
                    folder_label=str(existing_n.get("folder_label") or "personal_os"),
                    file_path=str(existing_n.get("file_path") or f"personal_os/{existing_n['note_key']}.md"),
                    content=str(payload.get("content") if payload.get("content") is not None else existing_n.get("content") or ""),
                    extra_tags=tags,
                )
                # Ensure tag-only updates (e.g. archive/restore) persist even when content_hash is unchanged
                if act in ("archive", "restore") or isinstance(payload.get("tags"), list):
                    with self.brain._lock:
                        bconn = self.brain._connect()
                        try:
                            bconn.execute(
                                "UPDATE notes SET tags_json = ? WHERE id = ?",
                                (json.dumps(sorted(set(tags)), ensure_ascii=False), int(entity_id)),
                            )
                            bconn.commit()
                        finally:
                            bconn.close()
                    saved = self.brain.get_note(int(entity_id)) or saved
                self._record_audit(entity="note", action=act, entity_id=str(entity_id), surface=surface, summary=f"Note {act}: #{entity_id}")
                return {"ok": True, "note": saved}
            if act == "delete" and entity_id:
                ok = self.brain.delete_note(int(entity_id))
                self._record_audit(entity="note", action="delete", entity_id=str(entity_id), surface=surface, risk="high", summary=f"Deleted note #{entity_id}")
                return {"ok": ok, "deleted_id": entity_id}

        # ── PROJECTS (PersonalOSEngine) ───────────────────────────────────────
        if ent == "project":
            if act == "list":
                return {"ok": True, "projects": self.pos.list_projects()}
            if act == "get" and entity_id:
                proj = self.pos.get_project(entity_id)
                return {"ok": True, "project": proj} if proj else {"ok": False, "error": f"Project '{entity_id}' not found."}
            if act in ("create", "update", "archive", "restore"):
                existing_p = self.pos.get_project(entity_id) if entity_id else None
                name = str(payload.get("name") or payload.get("title") or (existing_p or {}).get("name") or "").strip()
                if not name:
                    return {"ok": False, "error": "Project name is required"}
                status = "archived" if act == "archive" else ("active" if act == "restore" else str(payload.get("status") or (existing_p or {}).get("status") or "active"))
                saved = self.pos.upsert_project(
                    project_id=entity_id,
                    name=name,
                    summary=str(payload.get("summary") if payload.get("summary") is not None else (existing_p or {}).get("summary") or ""),
                    status=status,
                )
                self._record_audit(entity="project", action=act, entity_id=str(saved.get("id") or ""), surface=surface, summary=f"Project {act}: '{name}'")
                return {"ok": True, "project": saved}
            if act == "delete" and entity_id:
                existing_p = self.pos.get_project(entity_id)
                if not existing_p:
                    return {"ok": False, "error": f"Project '{entity_id}' not found."}
                # Soft-delete via status='deleted' so linked goals/tasks remain recoverable & auditable
                saved = self.pos.upsert_project(
                    project_id=entity_id,
                    name=str(existing_p.get("name") or ""),
                    summary=str(existing_p.get("summary") or ""),
                    status="deleted",
                )
                self._record_audit(entity="project", action="delete", entity_id=entity_id, surface=surface, risk="high", summary=f"Soft-deleted project '{existing_p.get('name')}'")
                return {"ok": True, "project": saved, "deleted_id": entity_id}

        # ── CALENDAR (Canonical SQLite pos_calendar_events) ───────────────────
        if ent == "calendar":
            if act == "create":
                return self.create_calendar_event(
                    title=str(payload.get("title") or ""),
                    start_iso=str(payload.get("start_at") or ""),
                    duration_min=int(payload.get("duration_min") or 60),
                    notes=str(payload.get("notes") or ""),
                    surface=surface,
                )
            if act == "get" and entity_id:
                ev = self.get_calendar_event(entity_id)
                return {"ok": True, "event": ev} if ev else {"ok": False, "error": f"Calendar event '{entity_id}' not found."}
            if act == "update" and entity_id:
                return self.update_calendar_event(
                    entity_id,
                    title=payload.get("title"),
                    start_iso=payload.get("start_at"),
                    duration_min=payload.get("duration_min"),
                    notes=payload.get("notes"),
                    status=payload.get("status"),
                    surface=surface,
                )
            if act == "delete" and entity_id:
                return self.update_calendar_event(entity_id, status="cancelled", surface=surface)
            if act == "restore" and entity_id:
                return self.update_calendar_event(entity_id, status="scheduled", surface=surface)
            if act == "conflicts":
                return self.detect_schedule_conflicts(target_date=payload.get("date"))
            if act == "list":
                return {"ok": True, "events": self._list_calendar_events(include_cancelled=bool(payload.get("include_cancelled", False)))}

        # ── FOCUS SESSIONS (Canonical SQLite pos_focus_sessions) ──────────────
        if ent == "focus":
            if act == "delete" and entity_id:
                with self._local_lock:
                    conn = self._connect()
                    try:
                        cur = conn.execute("DELETE FROM pos_focus_sessions WHERE id = ?", (entity_id,))
                        conn.commit()
                    finally:
                        conn.close()
                self._record_audit(entity="focus", action="delete", entity_id=entity_id, surface=surface, risk="high", summary=f"Deleted focus session {entity_id}")
                return {"ok": cur.rowcount > 0, "deleted_id": entity_id}
            return self.manage_focus_session(
                action=act,
                topic=str(payload.get("topic") or payload.get("title") or ""),
                task_id=payload.get("task_id"),
                project_id=payload.get("project_id"),
                duration_minutes=int(payload.get("duration_minutes") or 45),
                session_id=entity_id,
                surface=surface,
            )

        # ── ROUTINES (PersonalOSEngine.automation_rules, strict allowlist) ────
        if ent == "routine":
            if act == "list":
                return {"ok": True, "routines": self.pos.list_automation_rules()}
            if act == "get" and entity_id:
                rules = self.pos.list_automation_rules()
                found = next((r for r in rules if str(r.get("id") or "") == entity_id), None)
                return {"ok": True, "routine": found} if found else {"ok": False, "error": f"Routine '{entity_id}' not found."}
            if act == "history":
                return {"ok": True, "audit": self.pos.get_automation_audit(limit=int(payload.get("limit") or 30))}
            if act == "run":
                ev_type = str(payload.get("event_type") or "schedule").strip()
                res = self.pos.evaluate_automation_event(
                    event_type=ev_type,
                    payload=payload.get("event_payload") or {},
                    idempotency_key=str(payload.get("idempotency_key") or f"manual-{uuid.uuid4().hex[:8]}"),
                    dry_run=bool(payload.get("dry_run", False)),
                    ops_engine=self.ops,
                )
                return {"ok": True, **res}
            if act in ("create", "update", "pause", "resume"):
                existing_r = next((r for r in self.pos.list_automation_rules() if entity_id and str(r.get("id")) == entity_id), None)
                rule_name = str(payload.get("name") or payload.get("title") or (existing_r or {}).get("name") or "Personal Routine").strip()
                enabled = False if act == "pause" else (True if act == "resume" else bool(payload.get("enabled", True)))
                requested_action = str(payload.get("action_type") or (existing_r or {}).get("action_type") or "emit_proactive_notice").strip().lower()
                action_map = {
                    "daily_briefing": "emit_proactive_notice",
                    "notify": "emit_proactive_notice",
                    "reminder": "emit_proactive_notice",
                }
                resolved_action = action_map.get(requested_action, requested_action)
                action_payload = dict(payload.get("action_payload") or payload.get("action_config") or (existing_r or {}).get("action_payload") or {})
                if requested_action != resolved_action:
                    action_payload.setdefault("routine_kind", requested_action)
                try:
                    saved = self.pos.upsert_automation_rule(
                        rule_id=entity_id,
                        name=rule_name,
                        event_type=str(payload.get("event_type") or payload.get("trigger_type") or (existing_r or {}).get("event_type") or "schedule"),
                        conditions=payload.get("conditions") or payload.get("trigger_config") or (existing_r or {}).get("conditions") or {"expression": str(payload.get("schedule") or "07:00")},
                        action_type=resolved_action,
                        action_payload=action_payload,
                        enabled=enabled,
                    )
                except ValueError as exc:
                    return {"ok": False, "error": "routine_action_not_allowlisted", "message": str(exc)}
                self._record_audit(entity="routine", action=act, entity_id=str(saved.get("id") or ""), surface=surface, summary=f"Routine {act}: '{rule_name}'")
                return {"ok": True, "routine": saved}
            if act == "delete" and entity_id:
                with self._local_lock:
                    conn = self._connect()
                    try:
                        cur = conn.execute("DELETE FROM automation_rules WHERE id = ?", (entity_id,))
                        conn.commit()
                    finally:
                        conn.close()
                self._record_audit(entity="routine", action="delete", entity_id=entity_id, surface=surface, risk="high", summary=f"Deleted routine {entity_id}")
                return {"ok": cur.rowcount > 0, "deleted_id": entity_id}

        # ── TRANSACTIONS (Opt-In Personal Finance, Confirmation-Gated) ───────
        if ent == "transaction":
            if act == "record":
                return self.record_transactions(
                    payload.get("items") or [],
                    confirmation_token=tok,
                    surface=surface,
                    idempotency_key=payload.get("idempotency_key"),
                )
            if act == "summary":
                return self.get_spending_summary(
                    days=int(payload.get("days") or 30),
                    currency=str(payload.get("currency") or "IDR"),
                )

        # ── BRIEFING ──────────────────────────────────────────────────────────
        if ent == "briefing":
            return await self.build_personal_briefing()

        return {"ok": False, "error": f"Unsupported entity/action: {ent}/{act}"}

    # ── Universal Natural-Language POS Entrypoint ─────────────────────────────

    async def handle_channel_request(
        self,
        raw_text: str,
        *,
        channel: str,
        thread_id: str | None = None,
        owner_id: str = "owner",
        is_group: bool = False,
        confirmation_token: str | None = None,
        now: datetime | None = None,
        source_message_id: str | None = None,
        shadow_eval: bool = False,
    ) -> dict[str, Any]:
        """
        Phase 9 — Canonical cross-channel ingress adapter.
        Ensures Telegram, WhatsApp, Discord, Desktop Voice/Text, and AOI Web all consume
        the exact same NLP extraction, validation, clarification, confirmation, and storage contract.
        """
        ch = (channel or "").strip().lower()
        if ch not in SUPPORTED_CHANNELS:
            return {
                "ok": False,
                "handled": False,
                "error": f"unsupported_channel:{ch or 'empty'}",
                "channel": ch,
            }
        eff_thread = f"group:{thread_id or ch}" if is_group and not str(thread_id or "").startswith("group:") else thread_id
        shadow_meta = None
        if shadow_eval:
            shadow_meta = self.evaluator.run_shadow_eval(raw_text, source_channel=ch, now=now)

        res = await self.execute_natural_language(
            raw_text,
            thread_id=eff_thread,
            client_surface=ch,
            confirmation_token=confirmation_token,
            now=now,
            source_message_id=source_message_id,
            owner_id=owner_id,
            is_owner_dm=not is_group and not str(eff_thread or "").startswith("group:"),
        )
        out = {**res, "channel": ch, "originating_channel": ch, "is_group": bool(is_group)}
        if shadow_meta is not None:
            out["shadow_eval_latency_ms"] = shadow_meta["latency_ms"]
        return out

    async def execute_natural_language(
        self,
        raw_text: str,
        *,
        thread_id: str | None = None,
        client_surface: str = "aoi_web",
        confirmation_token: str | None = None,
        confirmed: bool = False,
        now: datetime | None = None,
        message_timestamp: Any = None,
        source_message_id: str | None = None,
        owner_id: str = "owner",
        is_owner_dm: bool = False,
    ) -> dict[str, Any]:
        text = (raw_text or "").strip()
        if not text:
            return {"ok": False, "handled": False, "intent": "NONE"}

        # If caller explicitly supplies a bound confirmation_token, execute that exact pending op!
        if confirmation_token and re.fullmatch(
            r"(?:ya|iya|yes|ok|oke|lanjut|lanjutkan|confirm|konfirmasi|gas|setuju|please|aja|dong)(?:[\s,]+(?:ya|iya|yes|ok|oke|lanjut|lanjutkan|confirm|konfirmasi|gas|setuju|please|aja|dong))*[.!?\s]*",
            text,
            re.I,
        ):
            res = await self.execute_confirmed_token(confirmation_token, surface=client_surface, thread_id=thread_id)
            return {"handled": True, "intent": "CONFIRM_PENDING", **res}

        # 0. Phase 1/9 Multi-Turn Clarification Continuation (thread-scoped + owner-only cross-channel DM continuity!)
        if thread_id or is_owner_dm:
            followup = self.clarifications.apply_followup(
                thread_id,
                text,
                now=now,
                tz=self.tz,
                user_id=owner_id,
                is_owner_dm=is_owner_dm,
            )
            if followup is not None:
                if followup["status"] == "cancelled":
                    return {
                        "ok": True,
                        "handled": True,
                        "mutated": False,
                        "intent": "CLARIFICATION_CANCELLED",
                        "summary": "Sip, rencana yang tadi dibatalkan.",
                    }
                resolved_ext = followup["extraction"]
                created: list[dict[str, Any]] = []
                for t_item in resolved_ext.get("tasks") or []:
                    due_iso = (
                        datetime.fromtimestamp(t_item["due_at_ms"] / 1000, tz=timezone.utc).astimezone(self.tz).isoformat()
                        if t_item.get("due_at_ms")
                        else None
                    )
                    res = await self.execute_crud(
                        entity="task",
                        action="create",
                        data={"title": t_item["title"], "due_at": due_iso, "recurrence": t_item.get("recurrence")},
                        surface=client_surface,
                        thread_id=thread_id,
                    )
                    if res.get("ok"):
                        created.append({"entity": "task", "title": t_item["title"], "due_at": due_iso})
                for e_item in resolved_ext.get("events") or []:
                    start_iso = (
                        datetime.fromtimestamp(e_item["start_at_ms"] / 1000, tz=timezone.utc).astimezone(self.tz).isoformat()
                        if e_item.get("start_at_ms")
                        else ""
                    )
                    res = await self.execute_crud(
                        entity="calendar",
                        action="create",
                        data={"title": e_item["title"], "start_at": start_iso, "duration_min": e_item.get("duration_min", 60)},
                        surface=client_surface,
                        thread_id=thread_id,
                    )
                    if res.get("ok"):
                        created.append({"entity": "calendar", "title": e_item["title"], "start_at": start_iso})
                titles = ", ".join(c["title"] for c in created)
                return {
                    "ok": True,
                    "handled": True,
                    "mutated": bool(created),
                    "intent": "CLARIFICATION_RESOLVED",
                    "created": created,
                    "extraction": resolved_ext,
                    "summary": f"Sip, sudah disimpan: {titles}." if created else "Klarifikasi diterima.",
                }

        # SAFETY GUARDRAIL 1: Explicit negative instructions NEVER mutate state
        if _NEGATION_GUARD_RE.search(text):
            return {
                "ok": True,
                "handled": True,
                "mutated": False,
                "intent": "NO_OP_NEGATED",
                "summary": "Siap, tidak ada perubahan yang dilakukan.",
            }

        # SAFETY GUARDRAIL 2: Hypotheticals NEVER mutate state (pass to conversational LLM)
        if _HYPOTHETICAL_GUARD_RE.search(text):
            return {
                "ok": False,
                "handled": False,
                "mutated": False,
                "intent": "NONE",
                "reason": "hypothetical_statement",
            }

        low = text.lower()

        # 1. Daily Briefing
        if re.search(r"\b(daily\s+briefing|briefing\s+hari\s+ini|agenda\s+hari\s+ini|morning\s+briefing|ringkasan\s+hari\s+ini)\b", low):
            brief = await self.build_personal_briefing(now=now)
            return {"ok": True, "handled": True, "intent": "DAILY_BRIEFING", "summary": brief["headline"], **brief}

        # 2. Schedule Conflict / Density Check
        if re.search(r"\b(jadwal.*padat|bentrok|schedule\s+conflict|konflik\s+jadwal)\b", low):
            temp = resolve_temporal_expression(text, now=now, tz=self.tz)
            target_day = temp.local_iso[:10] if temp.local_iso else (now or datetime.now(self.tz)).date().isoformat()
            info = self.detect_schedule_conflicts(target_date=target_day)
            msg = (
                f"Jadwal {target_day}: {info['event_count']} acara ({info['total_busy_minutes']} menit), "
                + (f"ada {len(info['conflicts'])} bentrok!" if info["conflicts"] else "tidak ada bentrok.")
            )
            return {"ok": True, "handled": True, "intent": "CHECK_CONFLICTS", "summary": msg, **info}

        # 3. Duplicate Merge / Cleanup (order-independent, confirmation-token protected)
        if re.search(r"\b(gabungin|gabung|merge)\b", low) and re.search(r"\b(task|todo|duplikat|duplicate|sama)\b", low):
            res = await self.merge_duplicate_tasks(confirmation_token=confirmation_token, surface=client_surface)
            return {"handled": True, "intent": "MERGE_DUPLICATES", **res}

        if re.search(r"\b(todo|task)\b", low) and re.search(r"\b(udah\s+selesai|sudah\s+selesai|completed|done)\b", low) and re.search(r"\b(beresin|archive|arsipin|bersihin|clean)\b", low):
            res = await self.bulk_archive_completed_tasks(confirmation_token=confirmation_token, surface=client_surface)
            return {"handled": True, "intent": "BULK_ARCHIVE_COMPLETED", **res}

        # 4. Task Breakdown Proposal
        m_break = re.search(r"\b(?:bikin|buat|create)\s+breakdown\s+(?:dari\s+|untuk\s+|of\s+)?(.+)", low)
        if m_break:
            prop = self.propose_task_breakdown(m_break.group(1).strip(" .!?"))
            return {"handled": True, "intent": "TASK_BREAKDOWN", **prop}

        # 5. Focus Session Start
        if re.search(r"\b(mau\s+fokus|mulai\s+fokus|start\s+focus|fokus\s+ngerjain)\b", low):
            m_min = re.search(r"(\d+)\s*(?:menit|min)", low)
            m_hr = re.search(r"(\d+|satu|dua|one|two)\s*(?:jam|hour)", low)
            mins = int(m_min.group(1)) if m_min else (60 if m_hr else 45)
            topic = re.sub(r"^.*?\b(?:fokus\s+ngerjain|mulai\s+fokus|start\s+focus|mau\s+fokus)\s*", "", text, flags=re.I)
            topic = re.sub(r"\b(\d+|satu|dua|one|two)\s*(?:jam|menit|hour|min)s?\b.*$", "", topic, flags=re.I).strip(" ,.!?")
            res = self.manage_focus_session(action="start", topic=topic or "Deep Focus", duration_minutes=mins, surface=client_surface)
            return {"handled": True, "intent": "START_FOCUS", **res}

        # 6. Universal Capture Inbox / SecondBrain Notes & Ideas (English + Indonesian, deduplicated)
        m_en_note_find = re.match(
            r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:find|search|look\s+up|show(?:\s+me)?)\s+(?:my\s+|the\s+)?notes?\s+(?:about|on|for)\s+(.+?)[.!?]*$",
            text,
            re.I,
        )
        if m_en_note_find and self.brain is not None:
            q_note = m_en_note_find.group(1).strip(" \"'.,!?")
            hits = self.brain.list_notes(query=q_note, limit=5)
            if hits:
                top_titles = ", ".join(str(h.get("title") or "Untitled") for h in hits[:3])
                return {
                    "ok": True,
                    "handled": True,
                    "mutated": False,
                    "intent": "FIND_NOTE",
                    "notes": hits,
                    "summary": f"Found {len(hits)} note{'s' if len(hits) != 1 else ''} about {q_note}: {top_titles}.",
                }
            return {
                "ok": True,
                "handled": True,
                "mutated": False,
                "intent": "FIND_NOTE",
                "notes": [],
                "summary": f"I couldn't find any saved notes about {q_note}.",
            }
        m_en_note_create = re.match(
            r"^(?:please\s+|can\s+you\s+|could\s+you\s+)?(?:(?:make|take|save|create|add|jot\s+down)\s+(?:a\s+)?note(?:\s+(?:that|about))?\s*[:,-]?\s*|remember\s+that\s+)(.+?)[.!?]*$",
            text,
            re.I,
        )
        if m_en_note_create and self.brain is not None:
            body = m_en_note_create.group(1).strip(" \"'")
            title = body[:80]
            res = await self.execute_crud(
                entity="note",
                action="create",
                data={"title": title, "content": body, "tags": ["note", client_surface]},
                surface=client_surface,
            )
            return {"handled": True, "intent": "CAPTURE_NOTE", **res}
        if re.search(r"\b(inget\s+juga\s+kalau|catet(?:in)?\s+ide|catat\s+ide|simpan\s+di\s+inbox|capture\s+this|simpan\s+catatan)\b", low):
            if self.brain is not None and re.search(r"\b(catet(?:in)?\s+ide|catat\s+ide|simpan\s+catatan)\b", low):
                ext_idea = extract_structured_intent(text, now=now, tz=self.tz, source_message_id=source_message_id)
                bucket = ext_idea.get("ideas") or ext_idea.get("notes") or [{"title": text, "tags": ["idea"]}]
                first = bucket[0]
                res = await self.execute_crud(
                    entity="note",
                    action="create",
                    data={"title": first["title"][:80], "content": text, "tags": first.get("tags", ["idea"])},
                    surface=client_surface,
                )
                return {"handled": True, "intent": "CAPTURE_IDEA", "extraction": ext_idea, "summary": f"Ide disimpan di Second Brain: {first['title'][:60]}.", **res}
            res = await self.execute_crud(entity="inbox", action="capture", data={"content": text}, surface=client_surface)
            return {"handled": True, "intent": "CAPTURE_INBOX", **res}

        # 6b. Phase 2 Recurrence NL Controls (pause / resume / skip recurring schedule)
        m_rec_ctrl = re.search(r"\b(pause|jeda|resume|lanjutkan|skip|lewati)\b.*\b(rutin|jadwal|recurrence|berulang|mingguan)\b", low)
        if m_rec_ctrl:
            verb = m_rec_ctrl.group(1)
            rec_act = "pause" if verb in ("pause", "jeda") else ("resume" if verb in ("resume", "lanjutkan") else "skip")
            ref = await self.resolve_task_reference(text, thread_id=thread_id)
            if ref.get("needs_clarification"):
                return {"ok": True, "handled": True, "mutated": False, "intent": "RECURRENCE_CLARIFY", **ref}
            if ref.get("ok") and ref.get("task"):
                tid = str(ref["task"]["id"])
                r_res = self.manage_recurrence(tid, action=rec_act, surface=client_surface)
                return {
                    "handled": True,
                    "intent": f"RECURRENCE_{rec_act.upper()}",
                    "summary": f"Jadwal berulang untuk '{ref['task']['title']}' berhasil di-{rec_act}." if r_res.get("ok") else r_res.get("error"),
                    **r_res,
                }

        # 6c. Phase 1/2/5 Multi-Entity Structured Extraction, Availability, Finance & Reminder-Only Mute
        ext = extract_structured_intent(text, now=now, tz=self.tz, source_message_id=source_message_id)
        is_valid, _ = validate_extraction(ext)
        if is_valid and ext["intents"] == ["CHECK_AVAILABILITY"] and ext["action_plan"]:
            plan = ext["action_plan"][0]
            avail = self.find_free_slots(
                target_date=str(plan.get("target_date") or (now or datetime.now(self.tz)).date().isoformat()),
                duration_min=int(plan.get("duration_min") or 60),
            )
            return {"handled": True, "intent": "CHECK_AVAILABILITY", "extraction": ext, **avail}
        if is_valid and ext["intents"] == ["CREATE_CONDITION"] and ext["conditions"] and self.conditions is not None:
            cond_spec = ext["conditions"][0]
            ref = await self.resolve_task_reference(text, thread_id=thread_id)
            if ref.get("needs_clarification"):
                return {"ok": True, "handled": True, "mutated": False, "intent": "CONDITION_CLARIFY", **ref}
            if ref.get("ok") and ref.get("task"):
                tid = str(ref["task"]["id"])
                eval_ms = cond_spec.get("evaluate_at_ms") or int(((now or datetime.now(self.tz)) + timedelta(days=1)).astimezone(timezone.utc).timestamp() * 1000)
                action_payload: dict[str, Any] = {}
                if cond_spec["action_type"] == "reschedule":
                    t_then = resolve_temporal_expression(cond_spec.get("then_text") or "", now=now, tz=self.tz)
                    if t_then.local_iso:
                        action_payload["target_due_at"] = t_then.local_iso
                c_res = self.conditions.create_condition(
                    task_id=tid,
                    evaluate_at_ms=int(eval_ms),
                    action_type=cond_spec["action_type"],
                    action_payload=action_payload,
                    surface=client_surface,
                )
                return {
                    "handled": True,
                    "intent": "CREATE_CONDITION",
                    "extraction": ext,
                    "summary": f"Aturan kondisional dibuat untuk '{ref['task']['title']}' ({cond_spec['action_type']}).",
                    **c_res,
                }
        if is_valid and ext["intents"] == ["RECORD_TRANSACTION"] and ext["transactions"]:
            tx_res = self.record_transactions(
                ext["transactions"],
                confirmation_token=confirmation_token,
                surface=client_surface,
                idempotency_key=ext.get("idempotency_key"),
            )
            return {"handled": True, "intent": "RECORD_TRANSACTION", "extraction": ext, **tx_res}
        if is_valid and ext["intents"] == ["MUTE_REMINDER"]:
            ref = await self.resolve_task_reference(text, thread_id=thread_id)
            if ref.get("needs_clarification"):
                return {"ok": True, "handled": True, "mutated": False, "intent": "MUTE_REMINDER_CLARIFY", **ref}
            if ref.get("ok") and ref.get("task"):
                tid = str(ref["task"]["id"])
                m_res = self.mute_reminders_for_task(tid, muted=True, surface=client_surface)
                return {
                    "ok": True,
                    "handled": True,
                    "mutated": True,
                    "task_deleted": False,
                    "intent": "MUTE_REMINDER",
                    "extraction": ext,
                    "summary": f"Pengingat untuk '{ref['task']['title']}' dimatikan (task tetap ada).",
                    **m_res,
                }
            return {
                "ok": True,
                "handled": True,
                "mutated": False,
                "task_deleted": False,
                "intent": "MUTE_REMINDER",
                "extraction": ext,
                "summary": "Siap, pengingat dimatikan tanpa menghapus task utamanya.",
            }
        if is_valid and (len(ext["tasks"]) + len(ext["events"])) >= 2:
            if ext["clarification_requests"]:
                if thread_id or is_owner_dm:
                    self.clarifications.set_pending(thread_id, ext, user_id=owner_id, is_owner_dm=is_owner_dm)
                return {
                    "ok": True,
                    "handled": True,
                    "mutated": False,
                    "needs_clarification": True,
                    "clarification_question": ext["clarification_requests"][0]["question"],
                    "intent": "MULTI_ENTITY_CLARIFY",
                    "extraction": ext,
                }
            idemp_key = ext.get("idempotency_key") or ""
            cached_multi = self._idempotency_get(idemp_key) if idemp_key else None
            if cached_multi is not None:
                return {**cached_multi, "deduplicated": True}

            created_multi: list[dict[str, Any]] = []
            created_reminders: list[dict[str, Any]] = []
            created_recurrences: list[dict[str, Any]] = []
            title_to_ids: dict[str, tuple[str | None, str | None]] = {}

            for t_item in ext["tasks"]:
                due_iso = (
                    datetime.fromtimestamp(t_item["due_at_ms"] / 1000, tz=timezone.utc).astimezone(self.tz).isoformat()
                    if t_item.get("due_at_ms")
                    else None
                )
                r = await self.execute_crud(
                    entity="task",
                    action="create",
                    data={"title": t_item["title"], "due_at": due_iso, "recurrence": t_item.get("recurrence")},
                    surface=client_surface,
                    thread_id=thread_id,
                )
                if r.get("ok") and r.get("task"):
                    tid = str(r["task"]["id"])
                    title_to_ids[t_item["title"]] = (tid, None)
                    created_multi.append({"entity": "task", "id": tid, "title": t_item["title"], "recurrence": t_item.get("recurrence")})
                    if t_item.get("recurrence"):
                        rec_r = self.create_recurrence_rule(
                            task_id=tid,
                            rrule=str(t_item["recurrence"]),
                            next_occurrence_ms=t_item.get("due_at_ms"),
                            surface=client_surface,
                        )
                        if rec_r.get("ok"):
                            created_recurrences.append(rec_r["recurrence"])

            for e_item in ext["events"]:
                start_iso = (
                    datetime.fromtimestamp(e_item["start_at_ms"] / 1000, tz=timezone.utc).astimezone(self.tz).isoformat()
                    if e_item.get("start_at_ms")
                    else ""
                )
                r = await self.execute_crud(
                    entity="calendar",
                    action="create",
                    data={"title": e_item["title"], "start_at": start_iso, "duration_min": e_item.get("duration_min", 60)},
                    surface=client_surface,
                    thread_id=thread_id,
                )
                if r.get("ok") and r.get("event"):
                    eid = str(r["event"]["id"])
                    title_to_ids[e_item["title"]] = (None, eid)
                    created_multi.append({"entity": "calendar", "id": eid, "title": e_item["title"]})

            for rem in ext["reminders"]:
                t_id, e_id = title_to_ids.get(rem.get("target_title", ""), (None, None))
                if t_id or e_id:
                    rem_r = self.create_reminder(
                        task_id=t_id,
                        event_id=e_id,
                        scheduled_at_ms=rem.get("scheduled_at_ms"),
                        offset_minutes=int(rem.get("offset_minutes") or 0),
                        surface=client_surface,
                    )
                    if rem_r.get("ok"):
                        created_reminders.append(rem_r["reminder"])

            summary_names = ", ".join(c["title"] for c in created_multi)
            multi_out = {
                "ok": True,
                "handled": True,
                "mutated": bool(created_multi),
                "deduplicated": False,
                "intent": "MULTI_ENTITY_CREATE",
                "created": created_multi,
                "reminders": created_reminders,
                "recurrence_rules": created_recurrences,
                "extraction": ext,
                "summary": f"Sip, {len(created_multi)} item disimpan: {summary_names}.",
            }
            if idemp_key:
                self._idempotency_record(idemp_key, "multi_entity_create", multi_out)
            return multi_out
        if (
            is_valid
            and ext["clarification_requests"]
            and (thread_id or is_owner_dm)
            and "CREATE_REMINDER" in ext["intents"]
            and ext["tasks"]
        ):
            self.clarifications.set_pending(thread_id, ext, user_id=owner_id, is_owner_dm=is_owner_dm)
            return {
                "ok": True,
                "handled": True,
                "mutated": False,
                "needs_clarification": True,
                "clarification_question": ext["clarification_requests"][0]["question"],
                "intent": "CLARIFY_SLOT",
                "extraction": ext,
            }

        # 7. Delegate Todos, Reminders, Follow-ups & Temporal Commands to TaskIntelligenceService
        task_res = await self.tasks_svc.execute_natural_language(
            text,
            thread_id=thread_id,
            client_surface=client_surface,
            now=now,
            allow_delete=False,
            message_timestamp=message_timestamp,
            source_message_id=source_message_id,
        )
        # Ensure single reminders/tasks created via TaskIntelligenceService are durably registered
        # in canonical pos_reminders + PersistentScheduler (fixes single-reminder bypass).
        if (
            self.reminders is not None
            and task_res.get("ok")
            and not task_res.get("needs_clarification")
            and not task_res.get("requires_confirmation")
        ):
            t_obj = task_res.get("task")
            intent_str = str(task_res.get("intent") or "")
            if isinstance(t_obj, dict) and t_obj.get("id"):
                tid = str(t_obj["id"])
                if intent_str in ("COMPLETE_TODO", "DELETE_TODO") or str(t_obj.get("statusName") or "").upper() in ("DONE", "CANCELLED"):
                    self.reminders.cancel_reminders_for_task(tid, source_interface=client_surface)
                else:
                    notes_s = str(t_obj.get("notes") or "")
                    rem_m = re.search(r"\[reminder_at:(\d+)\]", notes_s)
                    rec_m = re.search(r"\[recurrence:([^\]]+)\]", notes_s)
                    sched_ms = int(rem_m.group(1)) if rem_m else (int(t_obj["dueAt"]) if t_obj.get("dueAt") else None)
                    if sched_ms is not None:
                        synced = self.reminders.sync_task_reminder(
                            task_id=tid,
                            title=str(t_obj.get("title") or "Reminder"),
                            scheduled_at_ms=sched_ms,
                            rrule=rec_m.group(1).strip() if rec_m else None,
                            source_interface=client_surface,
                        )
                        if synced:
                            task_res["reminder"] = synced
        # Wrap NL delete previews with a bound confirmation token!
        if task_res.get("requires_confirmation") and task_res.get("entity") == "task" and task_res.get("action") == "delete":
            eid = str(task_res.get("entity_id") or "")
            if eid:
                token, exp_ms = self._issue_confirmation(
                    entity="task",
                    action="delete",
                    target_ids=[eid],
                    payload={"entity_id": eid, "data": {}},
                    risk="high",
                )
                task_res["confirmation_token"] = token
                task_res["confirmation_expires_at_ms"] = exp_ms
                task_res["target_ids"] = [eid]
        return task_res
