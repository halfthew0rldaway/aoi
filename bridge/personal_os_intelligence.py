"""
Personal OS Intelligence, Activity City, Timeline, Momentum, Knowledge Connections,
Prompt Shortcuts & Weekly Receipts (`personal_os_intelligence.py`).

Pure domain module (zero `friday_api` or `api.*` imports).
Reuses `personal_os.db`, `AOIEventFabric`, `FocusSessionEngine`, and `ReminderService`
with zero duplicate databases and zero fabricated activity metrics.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from event_fabric import ACTIVITY_CITY_EVENT_MAP, AOIEventFabric
from focus_engine import FocusSessionEngine

DEFAULT_PROMPT_SHORTCUTS: tuple[dict[str, Any], ...] = (
    {
        "id": "prompt-morning-brief",
        "label": "Morning Brief",
        "prompt": "Give me a crisp Morning Brief: today's overdue & upcoming reminders, active deadlines, weather/commute notes, and my highest-leverage next step.",
        "description": "Summarize schedule, deadlines, weather, and top priority",
        "sort_order": 1,
    },
    {
        "id": "prompt-skripsi-critique",
        "label": "Skripsi Critique",
        "prompt": "Review my latest skripsi progress or notes I paste next. Identify logical gaps, weak claims, missing citations, and concrete revision steps.",
        "description": "Structured critical review for thesis drafts and arguments",
        "sort_order": 2,
    },
    {
        "id": "prompt-vps-check",
        "label": "VPS Check",
        "prompt": "Check live AOI service health, Live Pulse telemetry, recent worker/scheduler errors, and memory status.",
        "description": "Inspect real VPS health, telemetry & scheduler diagnostics",
        "sort_order": 3,
    },
)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


class PersonalOSIntelligence:
    """Unified intelligence facade over existing AOI Personal OS data stores."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        event_fabric: AOIEventFabric,
        focus_engine: FocusSessionEngine,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.events = event_fabric
        self.focus = focus_engine
        self._schema_ready = False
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
                    CREATE TABLE IF NOT EXISTS aoi_knowledge_edges (
                        id TEXT PRIMARY KEY,
                        source_type TEXT NOT NULL,
                        source_id TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        target_type TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        evidence TEXT NOT NULL DEFAULT '',
                        confidence REAL NOT NULL DEFAULT 0.85,
                        verification_status TEXT NOT NULL DEFAULT 'confirmed',
                        provenance_json TEXT NOT NULL DEFAULT '{}',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        UNIQUE(source_type, source_id, relation, target_type, target_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_ke_src ON aoi_knowledge_edges(source_type, source_id);
                    CREATE INDEX IF NOT EXISTS idx_ke_tgt ON aoi_knowledge_edges(target_type, target_id);

                    CREATE TABLE IF NOT EXISTS aoi_prompt_shortcuts (
                        id TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        prompt TEXT NOT NULL,
                        description TEXT NOT NULL DEFAULT '',
                        variables_json TEXT NOT NULL DEFAULT '[]',
                        sort_order INTEGER NOT NULL DEFAULT 10,
                        is_default INTEGER NOT NULL DEFAULT 0,
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS aoi_weekly_receipts (
                        week_key TEXT PRIMARY KEY,
                        generated_at_ms INTEGER NOT NULL,
                        delivered_telegram_at_ms INTEGER,
                        payload_json TEXT NOT NULL
                    );
                    """
                )
                count = int(conn.execute("SELECT COUNT(*) FROM aoi_prompt_shortcuts").fetchone()[0])
                if count == 0:
                    ts = int(time.time() * 1000)
                    for item in DEFAULT_PROMPT_SHORTCUTS:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO aoi_prompt_shortcuts
                            (id, label, prompt, description, variables_json, sort_order, is_default, updated_at_ms)
                            VALUES (?, ?, ?, ?, '[]', ?, 1, ?)
                            """,
                            (item["id"], item["label"], item["prompt"], item["description"], item["sort_order"], ts),
                        )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Phase 4: Real Activity City & Unified Timeline ────────────────────────

    def build_activity_city(self, *, days: int = 84, tz_name: str = "Asia/Jakarta") -> dict[str, Any]:
        """Aggregate verified Event Fabric accomplishments into isometric Activity City districts."""
        tz = ZoneInfo(tz_name)
        now_ms = int(time.time() * 1000)
        since_ms = now_ms - max(7, min(180, int(days))) * 86_400_000
        ev_types = list(ACTIVITY_CITY_EVENT_MAP.keys())
        events = self.events.list_events(event_types=ev_types, since_ms=since_ms, limit=300)

        today = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).astimezone(tz).date()
        buckets: dict[str, dict[str, Any]] = {}
        for i in range(days - 1, -1, -1):
            d = (today - timedelta(days=i)).isoformat()
            buckets[d] = {
                "date": d,
                "focus": 0,
                "tasks": 0,
                "reminders": 0,
                "coding": 0,
                "academic": 0,
                "milestones": 0,
                "knowledge": 0,
                "total": 0,
                "districts": {},
            }

        totals = {"focus": 0, "tasks": 0, "reminders": 0, "coding": 0, "academic": 0, "milestones": 0, "knowledge": 0, "total": 0}
        for ev in events:
            prov = ev.get("provenance") or {}
            if not prov.get("verified", True):
                continue
            mapping = ACTIVITY_CITY_EVENT_MAP.get(ev["event_type"])
            if not mapping:
                continue
            act_kind, district = mapping
            d_key = datetime.fromtimestamp(ev["occurred_at_ms"] / 1000, tz=timezone.utc).astimezone(tz).strftime("%Y-%m-%d")
            bucket = buckets.get(d_key)
            if bucket is None:
                continue
            plural = {"focus": "focus", "task": "tasks", "reminder": "reminders", "coding": "coding", "academic": "academic", "milestone": "milestones", "knowledge": "knowledge"}[act_kind]
            bucket[plural] += 1
            bucket["total"] += 1
            bucket["districts"][district] = bucket["districts"].get(district, 0) + 1
            totals[plural] += 1
            totals["total"] += 1

        return {
            "ok": True,
            "days": list(buckets.values()),
            "totals": totals,
            "source": "aoi_event_fabric",
            "verified_only": True,
            "note": "Counts only verified real events from AOI Event Fabric; zero fabricated activity.",
        }

    def build_timeline(
        self,
        *,
        days: int = 14,
        domain: str | None = None,
        source: str | None = None,
        q: str | None = None,
        limit: int = 80,
    ) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        since_ms = now_ms - max(1, min(120, int(days))) * 86_400_000
        rows = self.events.list_events(source=source, q=q, since_ms=since_ms, limit=limit)
        items: list[dict[str, Any]] = []
        for ev in rows:
            ev_domain = ev["event_type"].split(".", 1)[0]
            if domain and ev_domain != domain.strip().lower():
                continue
            prov = ev.get("provenance") or {}
            items.append(
                {
                    "id": ev["event_id"],
                    "event_type": ev["event_type"],
                    "domain": ev_domain,
                    "source": ev["source"],
                    "entity_type": ev["entity_type"],
                    "entity_id": ev["entity_id"],
                    "occurred_at": ev["occurred_at"],
                    "occurred_at_ms": ev["occurred_at_ms"],
                    "title": str((ev.get("context") or {}).get("title") or ev["event_type"].replace(".", " ").title()),
                    "summary": str((ev.get("context") or {}).get("summary") or (ev.get("context") or {}).get("objective") or ""),
                    "verified": bool(prov.get("verified", True)),
                    "kind": str(prov.get("kind", "canonical")),
                    "context": ev.get("context") or {},
                }
            )
        return {"ok": True, "items": items, "count": len(items), "source": "aoi_event_fabric"}

    # ── Phase 5: Momentum Engine & Workload Forecast ──────────────────────────

    def compute_momentum(
        self,
        *,
        reminder_service: Any | None = None,
        tz_name: str = "Asia/Jakarta",
    ) -> dict[str, Any]:
        now_ms = int(time.time() * 1000)
        w0 = now_ms - 7 * 86_400_000
        w1 = now_ms - 14 * 86_400_000

        focus_sum = self.focus.history_and_summary(days=14, tz_name=tz_name)["summary"]
        cur_focus_min = int(focus_sum["week_minutes"])
        # Exact previous week focus minutes
        with self._lock:
            conn = self._connect()
            try:
                prev_sec = int(
                    conn.execute(
                        "SELECT COALESCE(SUM(elapsed_sec), 0) FROM aoi_focus_sessions WHERE status='completed' AND completed_at_ms >= ? AND completed_at_ms < ?",
                        (w1, w0),
                    ).fetchone()[0]
                    or 0
                )
            finally:
                conn.close()
        prev_focus_min = round(prev_sec / 60)

        ev_cur = self.events.list_events(since_ms=w0, limit=300)
        ev_prev = self.events.list_events(since_ms=w1, until_ms=w0, limit=300)

        rem_comp_cur = sum(1 for e in ev_cur if e["event_type"] == "reminder.completed")
        rem_comp_prev = sum(1 for e in ev_prev if e["event_type"] == "reminder.completed")
        snoozed_cur = sum(1 for e in ev_cur if e["event_type"] == "reminder.snoozed")
        resched_cur = sum(1 for e in ev_cur if e["event_type"] == "reminder.rescheduled")
        tasks_comp_cur = sum(1 for e in ev_cur if e["event_type"] == "task.completed")

        overdue_count = 0
        active_rem_count = 0
        if reminder_service is not None:
            try:
                listed = reminder_service.list_reminders(view="active", page_size=200)
                counts = listed.get("counts") or {}
                overdue_count = int(counts.get("overdue") or 0)
                active_rem_count = int(counts.get("active") or 0)
            except Exception:
                pass

        denom = rem_comp_cur + snoozed_cur
        rem_completion_rate = round((rem_comp_cur / denom) * 100) if denom > 0 else None

        observations: list[dict[str, str]] = []
        if cur_focus_min > prev_focus_min and cur_focus_min > 0:
            observations.append({
                "tone": "positive",
                "text": f"Focus time rose from {prev_focus_min}m to {cur_focus_min}m this week.",
                "basis": "aoi_focus_sessions (completed only)",
            })
        elif cur_focus_min == 0:
            observations.append({
                "tone": "neutral",
                "text": "No completed focus sessions recorded in the last 7 days yet.",
                "basis": "aoi_focus_sessions",
            })
        if overdue_count > 0:
            observations.append({
                "tone": "attention",
                "text": f"{overdue_count} active reminder{'s' if overdue_count != 1 else ''} currently overdue.",
                "basis": "pos_reminders",
            })
        if snoozed_cur >= 3:
            observations.append({
                "tone": "neutral",
                "text": f"Reminders were snoozed {snoozed_cur} times this week — consider shifting recurring times if needed.",
                "basis": "aoi_event_fabric (reminder.snoozed)",
            })
        if rem_comp_cur + tasks_comp_cur > 0:
            observations.append({
                "tone": "positive",
                "text": f"{rem_comp_cur} reminder(s) and {tasks_comp_cur} task(s) completed in the past 7 days.",
                "basis": "aoi_event_fabric",
            })

        return {
            "ok": True,
            "window_days": 7,
            "metrics": {
                "focus_minutes_week": cur_focus_min,
                "focus_minutes_prev_week": prev_focus_min,
                "focus_delta_min": cur_focus_min - prev_focus_min,
                "completed_sessions_week": focus_sum["completed_count"],
                "reminders_completed_week": rem_comp_cur,
                "reminders_completed_prev_week": rem_comp_prev,
                "reminder_completion_rate_pct": rem_completion_rate,
                "reminders_snoozed_week": snoozed_cur,
                "reminders_rescheduled_week": resched_cur,
                "tasks_completed_week": tasks_comp_cur,
                "overdue_commitments": overdue_count,
                "active_commitments": active_rem_count,
            },
            "definitions": {
                "focus_minutes_week": "Elapsed minutes from completed focus sessions only (last 7 days).",
                "reminder_completion_rate_pct": "completed / (completed + snoozed) over last 7 days; null when no activity.",
                "note": "Activity volume is descriptive context, never a measure of personal worth.",
            },
            "observations": observations,
        }

    def compute_workload_forecast(
        self,
        *,
        reminder_service: Any | None = None,
        days_ahead: int = 7,
        tz_name: str = "Asia/Jakarta",
    ) -> dict[str, Any]:
        tz = ZoneInfo(tz_name)
        now_ms = int(time.time() * 1000)
        today = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).astimezone(tz).date()
        slots: dict[str, dict[str, Any]] = {
            (today + timedelta(days=i)).isoformat(): {
                "date": (today + timedelta(days=i)).isoformat(),
                "reminders": 0,
                "high_priority": 0,
                "conflicts": False,
                "items": [],
            }
            for i in range(max(3, min(14, int(days_ahead))))
        }
        if reminder_service is not None:
            try:
                listed = reminder_service.list_reminders(view="active", page_size=200)
                for rem in listed.get("items") or []:
                    sched_ms = rem.get("scheduled_at_ms")
                    if not isinstance(sched_ms, (int, float)):
                        continue
                    dk = datetime.fromtimestamp(int(sched_ms) / 1000, tz=timezone.utc).astimezone(tz).strftime("%Y-%m-%d")
                    slot = slots.get(dk)
                    if slot is None:
                        continue
                    slot["reminders"] += 1
                    if str(rem.get("priority") or "").lower() in ("high", "urgent", "critical"):
                        slot["high_priority"] += 1
                    if len(slot["items"]) < 5:
                        slot["items"].append({
                            "id": rem.get("id"),
                            "title": rem.get("title"),
                            "priority": rem.get("priority"),
                        })
            except Exception:
                pass

        for slot in slots.values():
            slot["conflicts"] = slot["high_priority"] >= 2 or slot["reminders"] >= 5

        return {
            "ok": True,
            "days": list(slots.values()),
            "confidence": "medium" if reminder_service is not None else "low",
            "assumptions": [
                "Based on active scheduled canonical reminders only.",
                "Marks a day as heavy/conflicting when >= 2 high/urgent/critical items or >= 5 reminders land on the same date.",
            ],
        }

    # ── Phase 7: Living Knowledge Connections ─────────────────────────────────

    def create_connection(
        self,
        *,
        source_type: str,
        source_id: str,
        relation: str,
        target_type: str,
        target_id: str,
        evidence: str = "",
        confidence: float = 0.9,
        verification_status: str = "confirmed",
        provenance: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        st = source_type.strip().lower()[:40]
        si = source_id.strip()[:160]
        rel = relation.strip().lower()[:60]
        tt = target_type.strip().lower()[:40]
        ti = target_id.strip()[:160]
        if not (st and si and rel and tt and ti):
            raise ValueError("source_type, source_id, relation, target_type, target_id are required")
        vs = verification_status if verification_status in ("confirmed", "inferred", "needs_review") else "confirmed"
        conf = max(0.0, min(1.0, float(confidence)))
        ts = int(time.time() * 1000)
        eid = f"ke-{uuid.uuid4().hex[:10]}"
        prov = {"source": "personal_os", **(provenance or {})}
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    """
                    SELECT id FROM aoi_knowledge_edges
                    WHERE source_type=? AND source_id=? AND relation=? AND target_type=? AND target_id=?
                    """,
                    (st, si, rel, tt, ti),
                ).fetchone()
                if existing:
                    eid = str(existing[0])
                    conn.execute(
                        """
                        UPDATE aoi_knowledge_edges
                        SET evidence=?, confidence=?, verification_status=?, provenance_json=?, updated_at_ms=?
                        WHERE id=?
                        """,
                        (str(evidence)[:400], conf, vs, _json_dumps(prov), ts, eid),
                    )
                    created = False
                else:
                    conn.execute(
                        """
                        INSERT INTO aoi_knowledge_edges
                        (id, source_type, source_id, relation, target_type, target_id,
                         evidence, confidence, verification_status, provenance_json, created_at_ms, updated_at_ms)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (eid, st, si, rel, tt, ti, str(evidence)[:400], conf, vs, _json_dumps(prov), ts, ts),
                    )
                    created = True
                row = conn.execute("SELECT * FROM aoi_knowledge_edges WHERE id=?", (eid,)).fetchone()
                conn.commit()
            finally:
                conn.close()
        edge = self._row_to_edge(row)
        if created:
            try:
                self.events.publish(
                    event_type="knowledge.connection.created",
                    source="knowledge",
                    entity_type="knowledge_edge",
                    entity_id=eid,
                    context={"title": f"{st}:{si} -> {rel} -> {tt}:{ti}", "relation": rel},
                    provenance={"kind": "canonical", "verified": vs == "confirmed"},
                )
            except Exception:
                pass
        return {"ok": True, "created": created, "connection": edge}

    def _row_to_edge(self, row: sqlite3.Row | tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": str(row[0]),
            "source_type": str(row[1]),
            "source_id": str(row[2]),
            "relation": str(row[3]),
            "target_type": str(row[4]),
            "target_id": str(row[5]),
            "evidence": str(row[6] or ""),
            "confidence": float(row[7]),
            "verification_status": str(row[8]),
            "provenance": _json_loads(row[9], {}),
            "created_at_ms": int(row[10]),
            "updated_at_ms": int(row[11]),
        }

    def list_connections(self, *, entity_id: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if entity_id:
                    rows = conn.execute(
                        "SELECT * FROM aoi_knowledge_edges WHERE source_id=? OR target_id=? ORDER BY updated_at_ms DESC LIMIT ?",
                        (entity_id, entity_id, max(1, min(200, int(limit)))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM aoi_knowledge_edges ORDER BY updated_at_ms DESC LIMIT ?",
                        (max(1, min(200, int(limit))),),
                    ).fetchall()
            finally:
                conn.close()
        return [self._row_to_edge(r) for r in rows]

    def delete_connection(self, edge_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM aoi_knowledge_edges WHERE id=?", (edge_id,))
                conn.commit()
                deleted = (cur.rowcount or 0) > 0
            finally:
                conn.close()
        if deleted:
            try:
                self.events.publish(
                    event_type="knowledge.connection.removed",
                    source="knowledge",
                    entity_type="knowledge_edge",
                    entity_id=edge_id,
                    context={"title": f"Removed edge {edge_id}"},
                    provenance={"kind": "canonical", "verified": True},
                )
            except Exception:
                pass
        return deleted

    # ── Phase 9.2: Recurring Prompt Chips ─────────────────────────────────────

    def list_prompt_shortcuts(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, label, prompt, description, variables_json, sort_order, is_default, updated_at_ms FROM aoi_prompt_shortcuts ORDER BY sort_order ASC, label ASC"
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": str(r[0]),
                "label": str(r[1]),
                "prompt": str(r[2]),
                "description": str(r[3] or ""),
                "variables": _json_loads(r[4], []),
                "sort_order": int(r[5]),
                "is_default": bool(r[6]),
                "updated_at_ms": int(r[7]),
            }
            for r in rows
        ]

    def upsert_prompt_shortcut(
        self,
        *,
        shortcut_id: str | None = None,
        label: str,
        prompt: str,
        description: str = "",
        variables: list[str] | None = None,
        sort_order: int = 10,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_label = label.strip()[:60]
        clean_prompt = prompt.strip()[:2000]
        if not clean_label or not clean_prompt:
            raise ValueError("label and prompt are required")
        sid = shortcut_id.strip()[:64] if shortcut_id else f"prompt-{uuid.uuid4().hex[:8]}"
        ts = int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO aoi_prompt_shortcuts
                    (id, label, prompt, description, variables_json, sort_order, is_default, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        label=excluded.label,
                        prompt=excluded.prompt,
                        description=excluded.description,
                        variables_json=excluded.variables_json,
                        sort_order=excluded.sort_order,
                        updated_at_ms=excluded.updated_at_ms
                    """,
                    (sid, clean_label, clean_prompt, description.strip()[:200], _json_dumps(variables or []), int(sort_order), ts),
                )
                conn.commit()
            finally:
                conn.close()
        return next(x for x in self.list_prompt_shortcuts() if x["id"] == sid)

    def delete_prompt_shortcut(self, shortcut_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM aoi_prompt_shortcuts WHERE id=?", (shortcut_id,))
                conn.commit()
                return (cur.rowcount or 0) > 0
            finally:
                conn.close()

    # ── Phase 9.1: Sunday Receipts Weekly Digest ──────────────────────────────

    def generate_weekly_receipts(
        self,
        *,
        reminder_service: Any | None = None,
        token_ledger: Any | None = None,
        tz_name: str = "Asia/Jakarta",
        force: bool = False,
    ) -> dict[str, Any]:
        self.ensure_schema()
        tz = ZoneInfo(tz_name)
        now = datetime.now(timezone.utc).astimezone(tz)
        iso_y, iso_w, _ = now.isocalendar()
        week_key = f"{iso_y}-W{iso_w:02d}"

        if not force:
            with self._lock:
                conn = self._connect()
                try:
                    cached = conn.execute(
                        "SELECT payload_json, generated_at_ms, delivered_telegram_at_ms FROM aoi_weekly_receipts WHERE week_key=?",
                        (week_key,),
                    ).fetchone()
                finally:
                    conn.close()
            if cached:
                return {
                    "ok": True,
                    "week_key": week_key,
                    "cached": True,
                    "generated_at_ms": int(cached[1]),
                    "delivered_telegram_at_ms": cached[2],
                    "receipt": _json_loads(cached[0], {}),
                }

        momentum = self.compute_momentum(reminder_service=reminder_service, tz_name=tz_name)
        city = self.build_activity_city(days=7, tz_name=tz_name)
        token_summary: dict[str, Any] = {"available": False}
        if token_ledger is not None:
            try:
                usage = token_ledger.get_usage_summary() if hasattr(token_ledger, "get_usage_summary") else {}
                token_summary = {"available": bool(usage), "summary": usage}
            except Exception:
                token_summary = {"available": False}

        receipt = {
            "week_key": week_key,
            "generated_at": now.isoformat(),
            "metrics": momentum["metrics"],
            "activity_totals_7d": city["totals"],
            "observations": momentum["observations"],
            "definitions": momentum["definitions"],
            "tokens": token_summary,
        }
        ts = int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO aoi_weekly_receipts (week_key, generated_at_ms, delivered_telegram_at_ms, payload_json)
                    VALUES (?, ?, NULL, ?)
                    ON CONFLICT(week_key) DO UPDATE SET generated_at_ms=excluded.generated_at_ms, payload_json=excluded.payload_json
                    """,
                    (week_key, ts, _json_dumps(receipt)),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "week_key": week_key, "cached": False, "generated_at_ms": ts, "receipt": receipt}

    def sync_external_activity_to_fabric(self, *, store: Any | None = None) -> dict[str, Any]:
        """Idempotently ingest real cached GitHub commits & KULON submissions into AOI Event Fabric."""
        if store is None:
            return {"ok": True, "github_added": 0, "kulon_added": 0, "skipped": "no_store"}
        gh_added = 0
        kulon_added = 0

        # Real cached GitHub commits
        try:
            gh = store.get_github() if hasattr(store, "get_github") else None
            commits = []
            if isinstance(gh, dict):
                commits = gh.get("recent_commits") or gh.get("commits") or []
                if not commits and isinstance(gh.get("events"), list):
                    for ev in gh["events"][:20]:
                        if isinstance(ev, dict) and str(ev.get("type") or "") == "PushEvent":
                            for c in (ev.get("payload") or {}).get("commits") or []:
                                if isinstance(c, dict):
                                    commits.append({
                                        "sha": c.get("sha"),
                                        "message": c.get("message"),
                                        "repo": (ev.get("repo") or {}).get("name"),
                                        "ts": ev.get("created_at"),
                                    })
            for cm in commits[:25]:
                if not isinstance(cm, dict):
                    continue
                sha = str(cm.get("sha") or cm.get("id") or "").strip()
                if not sha:
                    continue
                msg = str(cm.get("message") or "GitHub commit").splitlines()[0][:140]
                repo = str(cm.get("repo") or cm.get("repository") or "")
                res = self.events.publish(
                    event_type="github.commit.detected",
                    source="github",
                    entity_type="commit",
                    entity_id=sha[:40],
                    context={"title": msg, "repo": repo},
                    provenance={"kind": "external_cached", "verified": True, "source": "github"},
                    idempotency_key=f"github.commit:{sha[:40]}",
                )
                if not res.get("duplicate"):
                    gh_added += 1
        except Exception:
            pass

        # Real cached KULON submissions (only explicitly submitted/completed entries)
        try:
            campus = store.get_campus() if hasattr(store, "get_campus") else None
            if isinstance(campus, dict):
                items = campus.get("submissions") or campus.get("assignments") or []
                for it in items[:40]:
                    if not isinstance(it, dict):
                        continue
                    submitted = bool(it.get("submitted")) or str(it.get("status") or "").lower() in ("submitted", "graded", "done")
                    if not submitted:
                        continue
                    aid = str(it.get("id") or it.get("cmid") or it.get("title") or "").strip()
                    if not aid:
                        continue
                    res = self.events.publish(
                        event_type="kulon.submission.detected",
                        source="kulon",
                        entity_type="submission",
                        entity_id=aid[:80],
                        context={"title": str(it.get("title") or it.get("name") or aid)[:140], "course": str(it.get("course") or "")},
                        provenance={"kind": "external_cached", "verified": True, "source": "kulon"},
                        idempotency_key=f"kulon.sub:{aid[:80]}",
                    )
                    if not res.get("duplicate"):
                        kulon_added += 1
        except Exception:
            pass

        return {"ok": True, "github_added": gh_added, "kulon_added": kulon_added}

    def format_weekly_receipt_telegram(self, receipt_res: dict[str, Any]) -> str:
        """Render a concise HTML Sunday Receipts Digest for Telegram."""
        import html as _html

        rec = receipt_res.get("receipt") or {}
        wk = _html.escape(str(receipt_res.get("week_key") or rec.get("week_key") or "This Week"))
        m = rec.get("metrics") or {}
        tot = rec.get("activity_totals_7d") or {}
        lines = [
            f"🧾 <b>FRIDAY · Weekly Receipts ({wk})</b>",
            "",
            f"• Focus: <b>{int(m.get('focus_minutes_week') or 0)}m</b> ({int(m.get('completed_sessions_week') or 0)} sessions)",
            f"• Reminders completed: <b>{int(m.get('reminders_completed_week') or 0)}</b> · snoozed: <b>{int(m.get('reminders_snoozed_week') or 0)}</b>",
            f"• Tasks completed: <b>{int(m.get('tasks_completed_week') or 0)}</b> · overdue now: <b>{int(m.get('overdue_commitments') or 0)}</b>",
            f"• Verified Activity City events: <b>{int(tot.get('total') or 0)}</b>",
        ]
        obs = rec.get("observations") or []
        if obs:
            lines.append("")
            for o in obs[:3]:
                lines.append(f"• {_html.escape(str(o.get('text') or ''))}")
        return "\n".join(lines)

    def deliver_weekly_receipt_telegram(
        self,
        *,
        send_fn: Callable[[str], dict[str, Any]],
        reminder_service: Any | None = None,
        token_ledger: Any | None = None,
        tz_name: str = "Asia/Jakarta",
        force: bool = False,
    ) -> dict[str, Any]:
        """Deliver the deduplicated Sunday Receipts Digest to Telegram once per ISO week."""
        res = self.generate_weekly_receipts(
            reminder_service=reminder_service,
            token_ledger=token_ledger,
            tz_name=tz_name,
            force=force,
        )
        week_key = res["week_key"]
        if not force and res.get("delivered_telegram_at_ms"):
            return {"ok": True, "skipped": "already_delivered_this_week", "week_key": week_key}
        msg = self.format_weekly_receipt_telegram(res)
        sent = send_fn(msg)
        if sent.get("ok"):
            ts = int(time.time() * 1000)
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE aoi_weekly_receipts SET delivered_telegram_at_ms = ? WHERE week_key = ?",
                        (ts, week_key),
                    )
                    conn.commit()
                finally:
                    conn.close()
            try:
                self.events.publish(
                    event_type="digest.weekly.generated",
                    source="receipts",
                    entity_type="weekly_receipt",
                    entity_id=week_key,
                    context={"title": f"Weekly Receipts {week_key} delivered"},
                    provenance={"kind": "canonical", "verified": True},
                    idempotency_key=f"digest.weekly.tg:{week_key}",
                )
            except Exception:
                pass
        return {"ok": bool(sent.get("ok")), "week_key": week_key, "telegram": sent}
