"""
AOI Unified Event Fabric (`event_fabric.py`).

Pure domain module (zero `friday_api` or `api.*` imports).
Reuses the existing `personal_os.db` SQLite connection & lock — zero duplicate databases
and zero always-running background daemons.

Provides:
- Canonical validated event schema (`event_id`, `event_type`, `source`, `entity_type`,
  `entity_id`, `occurred_at`, `recorded_at`, `revision`, `actor`, `context`,
  `correlation_id`, `idempotency_key`, `provenance`).
- Idempotent persistence with duplicate prevention (`UNIQUE(idempotency_key)`).
- Consumer registration with strict per-consumer failure isolation & status ledger
  (never marks a queued event as processed, never lets a failing consumer corrupt
  the source entity or block unrelated consumers).
- Bounded retention pruning and safe downtime reconciliation replay.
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

EventConsumer = Callable[[dict[str, Any]], dict[str, Any] | None]

_EVENT_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,3}$")

ALLOWED_EVENT_TYPES = frozenset(
    {
        "reminder.created",
        "reminder.updated",
        "reminder.completed",
        "reminder.acknowledged",
        "reminder.dismissed",
        "reminder.snoozed",
        "reminder.rescheduled",
        "reminder.cancelled",
        "reminder.undone",
        "task.created",
        "task.completed",
        "task.updated",
        "focus_session.started",
        "focus_session.paused",
        "focus_session.resumed",
        "focus_session.completed",
        "focus_session.cancelled",
        "focus_session.extended",
        "commitment.detected",
        "github.commit.detected",
        "calendar.event.changed",
        "kulon.submission.detected",
        "memory.retrieved",
        "knowledge.connection.created",
        "knowledge.connection.removed",
        "project.milestone.completed",
        "notification.missed_acknowledged",
        "digest.weekly.generated",
        "system.health.changed",
        # Friday 3.0 — Real-Time Conversational Intelligence, Planning & Execution
        "wake.detected",
        "wake.acknowledgement_requested",
        "audio.listening_started",
        "audio.partial_transcript",
        "audio.stable_segment",
        "audio.final_transcript",
        "audio.interruption_detected",
        "conversation.intent_detected",
        "conversation.intent_updated",
        "conversation.correction_received",
        "conversation.followup_received",
        "conversation.entity_resolved",
        "conversation.question_required",
        "plan.created",
        "plan.updated",
        "task.step_ready",
        "task.started",
        "task.progress",
        "task.failed",
        "task.cancelled",
        "task.superseded",
        "task.verified",
        "observation.received",
        "dialogue.response_ready",
        "voice.generation_started",
        "voice.playback_started",
        "voice.playback_interrupted",
        "voice.playback_completed",
        "notch.state_changed",
        # Live Desktop Vision & Multi-Monitor Automation Events
        "desktop.capture_started",
        "desktop.capture_stopped",
        "desktop.monitor_changed",
        "desktop.window_managed",
        "desktop.ui_inspected",
        "desktop.action_verified",
    }
)

# Events that represent genuine verified user/system accomplishments for Activity City
ACTIVITY_CITY_EVENT_MAP: dict[str, tuple[str, str]] = {
    "focus_session.completed": ("focus", "study"),
    "task.completed": ("task", "work"),
    "reminder.completed": ("reminder", "commitment"),
    "github.commit.detected": ("coding", "development"),
    "kulon.submission.detected": ("academic", "campus"),
    "project.milestone.completed": ("milestone", "project"),
    "knowledge.connection.created": ("knowledge", "graph"),
}


def _iso_from_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


class AOIEventFabric:
    """Lightweight persistent event bus living inside `personal_os.db`."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        auto_init: bool = True,
        retention_days: int = 120,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self._schema_ready = False
        self._retention_days = max(14, int(retention_days))
        self._consumers: dict[str, tuple[frozenset[str] | None, EventConsumer]] = {}
        self._consumers_lock = threading.Lock()
        if auto_init:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS aoi_event_fabric (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT UNIQUE NOT NULL,
                        event_type TEXT NOT NULL,
                        source TEXT NOT NULL,
                        entity_type TEXT NOT NULL,
                        entity_id TEXT NOT NULL,
                        occurred_at_ms INTEGER NOT NULL,
                        recorded_at_ms INTEGER NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 1,
                        actor TEXT NOT NULL DEFAULT 'owner',
                        context_json TEXT NOT NULL DEFAULT '{}',
                        correlation_id TEXT,
                        idempotency_key TEXT UNIQUE NOT NULL,
                        provenance_json TEXT NOT NULL DEFAULT '{}',
                        status TEXT NOT NULL DEFAULT 'recorded',
                        consumer_results_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_ef_type_time ON aoi_event_fabric(event_type, occurred_at_ms DESC);
                    CREATE INDEX IF NOT EXISTS idx_ef_entity ON aoi_event_fabric(entity_type, entity_id, seq DESC);
                    CREATE INDEX IF NOT EXISTS idx_ef_status ON aoi_event_fabric(status, seq ASC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def register_consumer(
        self,
        name: str,
        fn: EventConsumer,
        *,
        event_types: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        """Register an isolated consumer interested in specific event types (or all if None)."""
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Consumer name is required")
        filter_set = frozenset(event_types) if event_types else None
        with self._consumers_lock:
            self._consumers[clean_name] = (filter_set, fn)

    def _row_to_event(self, row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
        occ_ms = int(row[6])
        rec_ms = int(row[7])
        return {
            "seq": int(row[0]),
            "event_id": str(row[1]),
            "event_type": str(row[2]),
            "source": str(row[3]),
            "entity_type": str(row[4]),
            "entity_id": str(row[5]),
            "occurred_at_ms": occ_ms,
            "occurred_at": _iso_from_ms(occ_ms),
            "recorded_at_ms": rec_ms,
            "recorded_at": _iso_from_ms(rec_ms),
            "revision": int(row[8]),
            "actor": str(row[9]),
            "context": _json_loads(row[10], {}),
            "correlation_id": row[11],
            "idempotency_key": str(row[12]),
            "provenance": _json_loads(row[13], {}),
            "status": str(row[14]),
            "consumer_results": _json_loads(row[15], {}),
        }

    def publish(
        self,
        *,
        event_type: str,
        source: str,
        entity_type: str,
        entity_id: str,
        actor: str = "owner",
        revision: int = 1,
        context: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
        occurred_at_ms: int | None = None,
        correlation_id: str | None = None,
        idempotency_key: str | None = None,
        dispatch: bool = True,
    ) -> dict[str, Any]:
        """Validate, durably persist (idempotently), and dispatch an event to matching consumers."""
        self.ensure_schema()
        et = str(event_type or "").strip().lower()
        if not _EVENT_TYPE_RE.match(et) or et not in ALLOWED_EVENT_TYPES:
            raise ValueError(f"Invalid or unsupported event_type: {event_type!r}")
        src = str(source or "system").strip().lower()[:64]
        etype = str(entity_type or "entity").strip().lower()[:64]
        eid = str(entity_id or "").strip()[:160]
        if not eid:
            raise ValueError("entity_id is required")

        now_ms = int(time.time() * 1000)
        occ_ms = int(occurred_at_ms) if occurred_at_ms is not None else now_ms
        rev = max(1, int(revision or 1))
        idem = (
            str(idempotency_key).strip()[:180]
            if idempotency_key
            else f"{et}:{src}:{etype}:{eid}:r{rev}"
        )
        ev_id = f"ev-{uuid.uuid4().hex[:14]}"
        ctx_dict = context if isinstance(context, dict) else {}
        prov_dict = {
            "source": src,
            "verified": bool((provenance or {}).get("verified", True)),
            "kind": str((provenance or {}).get("kind", "canonical")),
            **(provenance or {}),
        }

        duplicate = False
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    """
                    SELECT seq, event_id, event_type, source, entity_type, entity_id,
                           occurred_at_ms, recorded_at_ms, revision, actor, context_json,
                           correlation_id, idempotency_key, provenance_json, status, consumer_results_json
                    FROM aoi_event_fabric WHERE idempotency_key = ?
                    """,
                    (idem,),
                ).fetchone()
                if existing:
                    duplicate = True
                    event = self._row_to_event(existing)
                else:
                    conn.execute(
                        """
                        INSERT INTO aoi_event_fabric
                        (event_id, event_type, source, entity_type, entity_id, occurred_at_ms,
                         recorded_at_ms, revision, actor, context_json, correlation_id,
                         idempotency_key, provenance_json, status, consumer_results_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'recorded', '{}')
                        """,
                        (
                            ev_id,
                            et,
                            src,
                            etype,
                            eid,
                            occ_ms,
                            now_ms,
                            rev,
                            str(actor or "owner")[:64],
                            _json_dumps(ctx_dict),
                            correlation_id,
                            idem,
                            _json_dumps(prov_dict),
                        ),
                    )
                    row = conn.execute(
                        """
                        SELECT seq, event_id, event_type, source, entity_type, entity_id,
                               occurred_at_ms, recorded_at_ms, revision, actor, context_json,
                               correlation_id, idempotency_key, provenance_json, status, consumer_results_json
                        FROM aoi_event_fabric WHERE event_id = ?
                        """,
                        (ev_id,),
                    ).fetchone()
                    conn.commit()
                    event = self._row_to_event(row)
            finally:
                conn.close()

        if not duplicate and dispatch:
            event = self._dispatch_consumers(event)
        return {"ok": True, "duplicate": duplicate, "event": event}

    def _dispatch_consumers(self, event: dict[str, Any]) -> dict[str, Any]:
        with self._consumers_lock:
            targets = [
                (name, fn)
                for name, (types_filter, fn) in self._consumers.items()
                if types_filter is None or event["event_type"] in types_filter
            ]
        if not targets:
            return event

        results: dict[str, Any] = dict(event.get("consumer_results") or {})
        any_failed = False
        for name, fn in targets:
            prev = results.get(name)
            if isinstance(prev, dict) and prev.get("status") == "ok":
                continue
            try:
                out = fn(event)
                results[name] = {
                    "status": "ok",
                    "at_ms": int(time.time() * 1000),
                    "detail": out if isinstance(out, dict) else {},
                }
            except Exception as exc:
                any_failed = True
                results[name] = {
                    "status": "failed",
                    "at_ms": int(time.time() * 1000),
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                }

        new_status = "partial_failed" if any_failed else "processed"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE aoi_event_fabric SET status = ?, consumer_results_json = ? WHERE event_id = ?",
                    (new_status, _json_dumps(results), event["event_id"]),
                )
                conn.commit()
            finally:
                conn.close()
        event["status"] = new_status
        event["consumer_results"] = results
        return event

    def replay_unprocessed(self, *, limit: int = 50) -> dict[str, Any]:
        """Safely retry consumers on events left `recorded` or `partial_failed` after downtime."""
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT seq, event_id, event_type, source, entity_type, entity_id,
                           occurred_at_ms, recorded_at_ms, revision, actor, context_json,
                           correlation_id, idempotency_key, provenance_json, status, consumer_results_json
                    FROM aoi_event_fabric
                    WHERE status IN ('recorded', 'partial_failed')
                    ORDER BY seq ASC LIMIT ?
                    """,
                    (max(1, min(200, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        events = [self._row_to_event(r) for r in rows]
        replayed = 0
        succeeded = 0
        for ev in events:
            updated = self._dispatch_consumers(ev)
            replayed += 1
            if updated["status"] == "processed":
                succeeded += 1
        return {"ok": True, "replayed": replayed, "succeeded": succeeded}

    def list_events(
        self,
        *,
        event_types: list[str] | None = None,
        source: str | None = None,
        entity_type: str | None = None,
        q: str | None = None,
        since_ms: int | None = None,
        until_ms: int | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.ensure_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if event_types:
            ph = ",".join("?" for _ in event_types)
            clauses.append(f"event_type IN ({ph})")
            params.extend(event_types)
        if source:
            clauses.append("source = ?")
            params.append(source.strip().lower())
        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type.strip().lower())
        if since_ms is not None:
            clauses.append("occurred_at_ms >= ?")
            params.append(int(since_ms))
        if until_ms is not None:
            clauses.append("occurred_at_ms <= ?")
            params.append(int(until_ms))
        if q:
            like = f"%{q.strip()}%"
            clauses.append("(event_type LIKE ? OR entity_id LIKE ? OR context_json LIKE ?)")
            params.extend([like, like, like])
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(300, int(limit))))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"""
                    SELECT seq, event_id, event_type, source, entity_type, entity_id,
                           occurred_at_ms, recorded_at_ms, revision, actor, context_json,
                           correlation_id, idempotency_key, provenance_json, status, consumer_results_json
                    FROM aoi_event_fabric {where_sql}
                    ORDER BY occurred_at_ms DESC, seq DESC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
            finally:
                conn.close()
        return [self._row_to_event(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                total = int(conn.execute("SELECT COUNT(*) FROM aoi_event_fabric").fetchone()[0])
                by_status = {
                    str(r[0]): int(r[1])
                    for r in conn.execute(
                        "SELECT status, COUNT(*) FROM aoi_event_fabric GROUP BY status"
                    ).fetchall()
                }
                latest = conn.execute(
                    "SELECT MAX(recorded_at_ms) FROM aoi_event_fabric"
                ).fetchone()[0]
            finally:
                conn.close()
        with self._consumers_lock:
            consumers = sorted(self._consumers.keys())
        return {
            "total": total,
            "by_status": by_status,
            "latest_recorded_at_ms": latest,
            "consumers": consumers,
        }

    def prune_old_events(self, *, now_ms: int | None = None) -> int:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        cutoff = ts - self._retention_days * 86_400_000
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM aoi_event_fabric WHERE occurred_at_ms < ? AND status = 'processed'",
                    (cutoff,),
                )
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()
