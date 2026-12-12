"""AOI / FRIDAY — Autonomous Knowledge Lifecycle, Classification & Self-Cleaning Engine.

Integrates directly with existing `learning_engine` (learning.db) and `intel_engine` (intel.db).
Never introduces a competing memory database, never deletes credentials/secrets, and never
lets a numeric score override mandatory protection or dependency safety rules.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

LIFECYCLE_LEVELS: dict[int, str] = {
    1: "critical_protected",
    2: "highly_important",
    3: "useful_retain",
    4: "low_value_cleanup_candidate",
    5: "expired_disposable",
}

LIFECYCLE_STATES = frozenset({
    "active",
    "archived",
    "pending_review",
    "quarantined",
    "deleted_tombstone",
})

_SECRET_PATTERN = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{16,}|-----BEGIN .*PRIVATE KEY-----)",
    re.I,
)


def _now_iso() -> str:
    return datetime.now(WIB).isoformat(timespec="seconds")


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=WIB)
        return dt
    except Exception:
        return None


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _text_hash(text: str) -> str:
    return hashlib.sha256(_normalize_text(text).encode("utf-8")).hexdigest()[:20]


class KnowledgeLifecycleEngine:
    """Autonomous multi-level knowledge classification, health scoring, review queue, quarantine & cleanup."""

    def __init__(self, learning_engine: Any, intel_engine: Any | None = None) -> None:
        self.learning = learning_engine
        self.intel = intel_engine
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        return self.learning._connect()

    def _ensure_schema(self) -> None:
        if hasattr(self.learning, "ensure_schema"):
            self.learning.ensure_schema()
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS knowledge_lifecycle_items (
                        item_key TEXT PRIMARY KEY,
                        item_type TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        level INTEGER NOT NULL DEFAULT 3,
                        state TEXT NOT NULL DEFAULT 'active',
                        protected INTEGER NOT NULL DEFAULT 0,
                        historical INTEGER NOT NULL DEFAULT 0,
                        health_score REAL NOT NULL DEFAULT 0.7,
                        dimensions_json TEXT NOT NULL DEFAULT '{}',
                        dependencies_count INTEGER NOT NULL DEFAULT 0,
                        content_hash TEXT NOT NULL DEFAULT '',
                        estimated_bytes INTEGER NOT NULL DEFAULT 0,
                        reason TEXT NOT NULL DEFAULT '',
                        last_assessed_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_review_queue (
                        item_key TEXT PRIMARY KEY,
                        item_type TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        title_preview TEXT NOT NULL DEFAULT '',
                        level INTEGER NOT NULL,
                        created_at TEXT NOT NULL,
                        last_verified_at TEXT NOT NULL,
                        last_recalled_at TEXT NOT NULL DEFAULT '',
                        reason TEXT NOT NULL,
                        evidence_json TEXT NOT NULL DEFAULT '[]',
                        dependencies_json TEXT NOT NULL DEFAULT '[]',
                        retention_score REAL NOT NULL,
                        recommended_action TEXT NOT NULL,
                        review_deadline TEXT NOT NULL,
                        reassessment_count INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'pending',
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_quarantine (
                        item_key TEXT PRIMARY KEY,
                        item_type TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        title_preview TEXT NOT NULL DEFAULT '',
                        previous_level INTEGER NOT NULL,
                        previous_state TEXT NOT NULL DEFAULT 'active',
                        reason TEXT NOT NULL,
                        quarantined_at TEXT NOT NULL,
                        quarantine_until TEXT NOT NULL,
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        estimated_bytes INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'quarantined'
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_cleanup_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        item_key TEXT NOT NULL,
                        item_type TEXT NOT NULL,
                        item_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        level INTEGER NOT NULL,
                        reason TEXT NOT NULL,
                        bytes_reclaimed INTEGER NOT NULL DEFAULT 0,
                        actor TEXT NOT NULL DEFAULT 'autonomous',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS knowledge_lifecycle_config (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                defaults = {
                    "review_days": "7",
                    "quarantine_hours": "72",
                    "auto_purge_paused": "0",
                }
                for k, v in defaults.items():
                    conn.execute(
                        "INSERT OR IGNORE INTO knowledge_lifecycle_config (key, value) VALUES (?, ?)",
                        (k, v),
                    )

    # -- Configuration --------------------------------------------------------

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT key, value FROM knowledge_lifecycle_config").fetchall()
        raw = {r["key"]: r["value"] for r in rows}
        return {
            "review_days": max(1, min(90, int(raw.get("review_days") or 7))),
            "quarantine_hours": max(1, min(720, int(raw.get("quarantine_hours") or 72))),
            "auto_purge_paused": str(raw.get("auto_purge_paused") or "0") == "1",
        }

    def update_config(
        self,
        *,
        review_days: int | None = None,
        quarantine_hours: int | None = None,
        auto_purge_paused: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                if review_days is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO knowledge_lifecycle_config (key, value) VALUES ('review_days', ?)",
                        (str(max(1, min(90, int(review_days)))),),
                    )
                if quarantine_hours is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO knowledge_lifecycle_config (key, value) VALUES ('quarantine_hours', ?)",
                        (str(max(1, min(720, int(quarantine_hours)))),),
                    )
                if auto_purge_paused is not None:
                    conn.execute(
                        "INSERT OR REPLACE INTO knowledge_lifecycle_config (key, value) VALUES ('auto_purge_paused', ?)",
                        ("1" if auto_purge_paused else "0",),
                    )
        return self.get_config()

    # -- Multi-Dimensional Health Scoring & Classification --------------------

    def evaluate_item(
        self,
        item: dict[str, Any],
        *,
        item_type: str,
        dependencies_count: int = 0,
        is_duplicate: bool = False,
        manual_protected: bool = False,
        manual_historical: bool = False,
        manual_level: int | None = None,
        now_dt: datetime | None = None,
    ) -> dict[str, Any]:
        """Compute multi-dimensional health score & level with mandatory safety overrides."""
        now = now_dt or datetime.now(WIB)
        text = str(item.get("fact") or item.get("summary") or item.get("lesson") or "")
        category = str(item.get("category") or "context").lower()
        sensitivity = str(item.get("sensitivity") or "normal").lower()
        status = str(item.get("status") or "active").lower()
        evidence_quality = str(item.get("evidence_quality") or "explicit_user").lower()
        recalls = int(item.get("times_recalled") or item.get("corroboration_count") or 0)
        confidence = float(item.get("confidence") or 0.75)

        created_dt = _parse_dt(item.get("created_at") or item.get("timestamp")) or now
        updated_dt = _parse_dt(item.get("updated_at") or item.get("last_updated")) or created_dt
        valid_to_dt = _parse_dt(item.get("valid_to") or item.get("expires_at"))
        age_days = max(0.0, (now - updated_dt).total_seconds() / 86400.0)

        expired = bool(valid_to_dt is not None and valid_to_dt <= now)
        superseded = status in {"superseded", "corrected"} or bool(item.get("superseded_by"))
        user_protected = (
            manual_protected
            or bool(item.get("protected"))
            or bool(item.get("pinned"))
            or sensitivity in {"protected", "tier0", "tier1", "sensitive"}
            or bool(_SECRET_PATTERN.search(text))
        )

        # Distinct dimensional scores (0..1)
        freshness = round(max(0.05, 1.0 - min(age_days / 180.0, 0.92)), 3)
        reliability = round(
            max(0.1, min(1.0, self.learning.EVIDENCE_QUALITY_WEIGHTS.get(evidence_quality, 0.65) * 0.6 + confidence * 0.4)),
            3,
        )
        historical_importance = round(
            0.95
            if (manual_historical or category in {"identity", "decision", "constraint", "architecture", "project"})
            else 0.45 if age_days > 45
            else 0.35,
            3,
        )
        retrieval_usefulness = round(min(1.0, 0.25 + recalls * 0.12), 3)
        dependency_score = round(min(1.0, dependencies_count * 0.35), 3)
        redundancy_score = 1.0 if is_duplicate else 0.0
        relevance = round(
            max(
                0.05,
                min(
                    1.0,
                    (0.35 if category in {"identity", "decision", "project", "preference", "constraint"} else 0.2)
                    + freshness * 0.25
                    + retrieval_usefulness * 0.25
                    + (0.2 if dependencies_count > 0 else 0.0)
                    - (0.35 if expired else 0.0)
                    - (0.3 if superseded else 0.0),
                ),
            ),
            3,
        )

        # Weighted health score
        health_score = round(
            max(
                0.02,
                min(
                    1.0,
                    relevance * 0.26
                    + freshness * 0.14
                    + reliability * 0.18
                    + historical_importance * 0.18
                    + retrieval_usefulness * 0.12
                    + dependency_score * 0.12
                    - redundancy_score * 0.32
                    - (0.28 if expired else 0.0),
                ),
            ),
            3,
        )

        # Mandatory safety & classification overrides (score NEVER overrides safety)
        reason_parts: list[str] = []
        if user_protected:
            level = 1
            reason_parts.append("protected_or_critical_identity")
        elif manual_level in {1, 2, 3, 4, 5}:
            level = manual_level
            reason_parts.append("user_assigned_level")
        elif dependencies_count > 0:
            level = 1 if historical_importance >= 0.85 else 2
            reason_parts.append(f"active_dependencies:{dependencies_count}")
        elif manual_historical or (category in {"decision", "identity", "constraint", "architecture"} and not expired):
            level = 2
            reason_parts.append(f"important_domain:{category}")
        elif is_duplicate and not user_protected:
            level = 5
            reason_parts.append("confirmed_duplicate")
        elif expired and category in {"temporary", "ephemeral", "reminder", "cache", "context"}:
            level = 5
            reason_parts.append("expired_temporary")
        elif superseded and dependencies_count == 0:
            level = 4 if historical_importance < 0.7 else 3
            reason_parts.append("superseded_record")
        elif health_score >= 0.62:
            level = 3
            reason_parts.append("active_useful_knowledge")
        elif health_score >= 0.40:
            level = 4
            reason_parts.append("low_utility_review_candidate")
        else:
            level = 5
            reason_parts.append("low_value_disposable")

        if user_protected:
            recommended_action = "protect"
        elif level <= 2:
            recommended_action = "archive_historical" if (superseded or expired) else "retain"
        elif level == 3:
            recommended_action = "retain"
        elif level == 4:
            recommended_action = "review_queue"
        else:
            recommended_action = "auto_quarantine"

        return {
            "level": level,
            "level_name": LIFECYCLE_LEVELS[level],
            "health_score": health_score,
            "recommended_action": recommended_action,
            "reason": ", ".join(reason_parts),
            "dimensions": {
                "relevance": relevance,
                "freshness": freshness,
                "reliability": reliability,
                "historical_importance": historical_importance,
                "retrieval_usefulness": retrieval_usefulness,
                "redundancy": redundancy_score,
                "dependency_score": dependency_score,
                "confidence": round(confidence, 3),
                "expired": expired,
                "user_protected": user_protected,
            },
        }

    # -- Incremental Lifecycle Cycle (Assess, Review, Quarantine, Purge) ------

    def run_lifecycle_cycle(
        self,
        *,
        batch_limit: int = 40,
        now_dt: datetime | None = None,
    ) -> dict[str, Any]:
        """Incremental deterministic assessment, delayed-review reassessment, quarantine, and safe purge."""
        now = now_dt or datetime.now(WIB)
        now_str = now.isoformat(timespec="seconds")
        cfg = self.get_config()
        assessed = 0
        queued_for_review = 0
        reassessed_reviews = 0
        quarantined_count = 0
        purged_count = 0
        bytes_reclaimed = 0

        with self._lock:
            with self._connect() as conn:
                # 1. Dependency map from causal_edges
                dep_counts: dict[str, int] = {}
                try:
                    for edge in conn.execute("SELECT source_label, target_label FROM causal_edges").fetchall():
                        for lbl in (edge["source_label"], edge["target_label"]):
                            k = _normalize_text(str(lbl))
                            dep_counts[k] = dep_counts.get(k, 0) + 1
                except sqlite3.OperationalError:
                    pass

                # 2. Assess active personal_facts incrementally
                facts = conn.execute(
                    "SELECT * FROM personal_facts WHERE status = 'active' ORDER BY updated_at ASC LIMIT ?",
                    (max(5, min(100, batch_limit)),),
                ).fetchall()

                seen_hashes: dict[str, int] = {}
                for row in facts:
                    f = dict(row)
                    fid = int(f["id"])
                    ikey = f"fact:{fid}"
                    fact_txt = str(f.get("fact") or "")
                    chash = _text_hash(fact_txt)
                    is_dup = chash in seen_hashes and seen_hashes[chash] != fid
                    if chash not in seen_hashes:
                        seen_hashes[chash] = fid

                    existing_meta = conn.execute(
                        "SELECT protected, historical, level, state FROM knowledge_lifecycle_items WHERE item_key = ?",
                        (ikey,),
                    ).fetchone()
                    manual_prot = bool(existing_meta["protected"]) if existing_meta else False
                    manual_hist = bool(existing_meta["historical"]) if existing_meta else False
                    manual_lvl = int(existing_meta["level"]) if (existing_meta and existing_meta["state"] == "active" and manual_prot) else None

                    # Check dependency via fact text or superseded_by references
                    dep_cnt = dep_counts.get(_normalize_text(fact_txt[:80]), 0)
                    sup_refs = conn.execute(
                        "SELECT COUNT(*) FROM personal_facts WHERE superseded_by = ?",
                        (fid,),
                    ).fetchone()[0]
                    dep_cnt += int(sup_refs or 0)

                    ev = self.evaluate_item(
                        f,
                        item_type="fact",
                        dependencies_count=dep_cnt,
                        is_duplicate=is_dup,
                        manual_protected=manual_prot,
                        manual_historical=manual_hist,
                        manual_level=manual_lvl,
                        now_dt=now,
                    )
                    est_bytes = len(json.dumps(f, ensure_ascii=False).encode("utf-8"))
                    assessed += 1

                    cur_state = existing_meta["state"] if existing_meta else "active"
                    if ev["level"] == 5 and ev["recommended_action"] == "auto_quarantine" and not cfg["auto_purge_paused"]:
                        # Move disposable / duplicate to reversible quarantine first
                        q_until = (now + timedelta(hours=cfg["quarantine_hours"])).isoformat(timespec="seconds")
                        conn.execute(
                            "UPDATE personal_facts SET status = 'archived', updated_at = ? WHERE id = ?",
                            (now_str, fid),
                        )
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO knowledge_quarantine
                                (item_key, item_type, item_id, title_preview, previous_level, previous_state, reason, quarantined_at, quarantine_until, payload_json, estimated_bytes, status)
                            VALUES (?, 'fact', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'quarantined')
                            """,
                            (ikey, str(fid), fact_txt[:140], ev["level"], cur_state, ev["reason"], now_str, q_until, json.dumps(f, default=str), est_bytes),
                        )
                        cur_state = "quarantined"
                        quarantined_count += 1
                    elif ev["level"] == 4 and cur_state == "active":
                        # Put into delayed-decision review queue
                        deadline = (now + timedelta(days=cfg["review_days"])).isoformat(timespec="seconds")
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO knowledge_review_queue
                                (item_key, item_type, item_id, title_preview, level, created_at, last_verified_at, last_recalled_at, reason, evidence_json, dependencies_json, retention_score, recommended_action, review_deadline, reassessment_count, status, updated_at)
                            VALUES (?, 'fact', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'pending', ?)
                            """,
                            (
                                ikey,
                                str(fid),
                                fact_txt[:140],
                                ev["level"],
                                str(f.get("created_at") or now_str),
                                str(f.get("updated_at") or now_str),
                                str(f.get("last_recalled_at") or ""),
                                ev["reason"],
                                json.dumps([ev["dimensions"]]),
                                json.dumps({"dependencies_count": dep_cnt}),
                                ev["health_score"],
                                "review_or_quarantine",
                                deadline,
                                now_str,
                            ),
                        )
                        cur_state = "pending_review"
                        queued_for_review += 1

                    conn.execute(
                        """
                        INSERT OR REPLACE INTO knowledge_lifecycle_items
                            (item_key, item_type, item_id, level, state, protected, historical, health_score, dimensions_json, dependencies_count, content_hash, estimated_bytes, reason, last_assessed_at)
                        VALUES (?, 'fact', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ikey,
                            str(fid),
                            ev["level"],
                            cur_state,
                            1 if (manual_prot or ev["dimensions"]["user_protected"]) else 0,
                            1 if manual_hist else 0,
                            ev["health_score"],
                            json.dumps(ev["dimensions"]),
                            dep_cnt,
                            chash,
                            est_bytes,
                            ev["reason"],
                            now_str,
                        ),
                    )

                # 3. Reassess expired unanswered review items (never leave stuck forever; never violate protection)
                due_reviews = conn.execute(
                    "SELECT * FROM knowledge_review_queue WHERE status = 'pending' AND review_deadline <= ?",
                    (now_str,),
                ).fetchall()
                for rev in due_reviews:
                    reassessed_reviews += 1
                    rkey = rev["item_key"]
                    rid = int(rev["item_id"])
                    frow = conn.execute("SELECT * FROM personal_facts WHERE id = ?", (rid,)).fetchone()
                    lmeta = conn.execute(
                        "SELECT protected, historical, dependencies_count FROM knowledge_lifecycle_items WHERE item_key = ?",
                        (rkey,),
                    ).fetchone()
                    if not frow:
                        conn.execute("UPDATE knowledge_review_queue SET status = 'resolved', updated_at = ? WHERE item_key = ?", (now_str, rkey))
                        continue
                    fdict = dict(frow)
                    prot = bool(lmeta["protected"]) if lmeta else False
                    hist = bool(lmeta["historical"]) if lmeta else False
                    deps = int(lmeta["dependencies_count"]) if lmeta else 0
                    ev2 = self.evaluate_item(
                        fdict,
                        item_type="fact",
                        dependencies_count=deps,
                        manual_protected=prot,
                        manual_historical=hist,
                        now_dt=now,
                    )
                    if ev2["level"] <= 2 or prot or hist or deps > 0:
                        # Uncertain or protected: retain/archive and resolve review
                        conn.execute(
                            "UPDATE knowledge_review_queue SET status = 'retained', reassessment_count = reassessment_count + 1, updated_at = ? WHERE item_key = ?",
                            (now_str, rkey),
                        )
                        conn.execute(
                            "UPDATE knowledge_lifecycle_items SET state = 'active', level = ?, last_assessed_at = ? WHERE item_key = ?",
                            (ev2["level"], now_str, rkey),
                        )
                    elif not cfg["auto_purge_paused"] and ev2["health_score"] < 0.48:
                        # Confirmed obsolete after unanswered deadline -> downgrade to quarantine
                        q_until = (now + timedelta(hours=cfg["quarantine_hours"])).isoformat(timespec="seconds")
                        est_b = len(json.dumps(fdict, default=str).encode("utf-8"))
                        conn.execute("UPDATE personal_facts SET status = 'archived', updated_at = ? WHERE id = ?", (now_str, rid))
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO knowledge_quarantine
                                (item_key, item_type, item_id, title_preview, previous_level, previous_state, reason, quarantined_at, quarantine_until, payload_json, estimated_bytes, status)
                            VALUES (?, 'fact', ?, ?, ?, 'pending_review', 'unanswered_review_reassessed_obsolete', ?, ?, ?, ?, 'quarantined')
                            """,
                            (rkey, str(rid), str(fdict.get("fact") or "")[:140], ev2["level"], now_str, q_until, json.dumps(fdict, default=str), est_b),
                        )
                        conn.execute(
                            "UPDATE knowledge_review_queue SET status = 'downgraded_quarantine', reassessment_count = reassessment_count + 1, updated_at = ? WHERE item_key = ?",
                            (now_str, rkey),
                        )
                        conn.execute(
                            "UPDATE knowledge_lifecycle_items SET state = 'quarantined', level = 5, last_assessed_at = ? WHERE item_key = ?",
                            (now_str, rkey),
                        )
                        quarantined_count += 1
                    else:
                        # Schedule next reassessment
                        next_dl = (now + timedelta(days=cfg["review_days"])).isoformat(timespec="seconds")
                        conn.execute(
                            "UPDATE knowledge_review_queue SET review_deadline = ?, reassessment_count = reassessment_count + 1, retention_score = ?, updated_at = ? WHERE item_key = ?",
                            (next_dl, ev2["health_score"], now_str, rkey),
                        )

                # 4. Permanently purge expired quarantine items (after safety check + tombstone log)
                if not cfg["auto_purge_paused"]:
                    expired_q = conn.execute(
                        "SELECT * FROM knowledge_quarantine WHERE status = 'quarantined' AND quarantine_until <= ?",
                        (now_str,),
                    ).fetchall()
                    for q in expired_q:
                        qkey = q["item_key"]
                        qid = int(q["item_id"])
                        lmeta = conn.execute(
                            "SELECT protected, dependencies_count FROM knowledge_lifecycle_items WHERE item_key = ?",
                            (qkey,),
                        ).fetchone()
                        if lmeta and (bool(lmeta["protected"]) or int(lmeta["dependencies_count"]) > 0):
                            continue
                        b = int(q["estimated_bytes"] or 0)
                        conn.execute("DELETE FROM personal_facts WHERE id = ? AND status = 'archived'", (qid,))
                        conn.execute("UPDATE knowledge_quarantine SET status = 'purged', payload_json = '{}' WHERE item_key = ?", (qkey,))
                        conn.execute(
                            "UPDATE knowledge_lifecycle_items SET state = 'deleted_tombstone', last_assessed_at = ? WHERE item_key = ?",
                            (now_str, qkey),
                        )
                        conn.execute(
                            """
                            INSERT INTO knowledge_cleanup_log
                                (item_key, item_type, item_id, action, level, reason, bytes_reclaimed, actor, created_at)
                            VALUES (?, ?, ?, 'permanent_purge', ?, ?, ?, 'autonomous', ?)
                            """,
                            (qkey, q["item_type"], q["item_id"], int(q["previous_level"]), q["reason"], b, now_str),
                        )
                        purged_count += 1
                        bytes_reclaimed += b

        return {
            "ok": True,
            "assessed": assessed,
            "queued_for_review": queued_for_review,
            "reassessed_reviews": reassessed_reviews,
            "quarantined": quarantined_count,
            "purged": purged_count,
            "bytes_reclaimed": bytes_reclaimed,
            "auto_purge_paused": cfg["auto_purge_paused"],
            "ran_at": now_str,
        }

    # -- User Actions (Protect, Historical, Approve, Reject, Restore) ---------

    def apply_user_action(
        self,
        item_type: str,
        item_id: str,
        action: str,
        *,
        level: int | None = None,
    ) -> dict[str, Any]:
        ikey = f"{item_type}:{item_id}"
        now_str = _now_iso()
        act = action.strip().lower()

        with self._lock:
            with self._connect() as conn:
                if act == "protect":
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET protected = 1, level = 1, state = 'active', reason = 'user_protected', last_assessed_at = ? WHERE item_key = ?",
                        (now_str, ikey),
                    )
                    conn.execute("UPDATE knowledge_review_queue SET status = 'protected', updated_at = ? WHERE item_key = ?", (now_str, ikey))
                    if item_type == "fact":
                        conn.execute("UPDATE personal_facts SET status = 'active', sensitivity = 'protected', updated_at = ? WHERE id = ?", (now_str, int(item_id)))
                elif act == "unprotect":
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET protected = 0, last_assessed_at = ? WHERE item_key = ?",
                        (now_str, ikey),
                    )
                elif act == "mark_historical":
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET historical = 1, level = 2, state = 'archived', reason = 'user_marked_historical', last_assessed_at = ? WHERE item_key = ?",
                        (now_str, ikey),
                    )
                    conn.execute("UPDATE knowledge_review_queue SET status = 'retained_historical', updated_at = ? WHERE item_key = ?", (now_str, ikey))
                elif act == "reject_keep":
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET state = 'active', level = 2, reason = 'user_rejected_deletion', last_assessed_at = ? WHERE item_key = ?",
                        (now_str, ikey),
                    )
                    conn.execute("UPDATE knowledge_review_queue SET status = 'rejected_keep', updated_at = ? WHERE item_key = ?", (now_str, ikey))
                elif act == "approve_delete":
                    lmeta = conn.execute("SELECT protected FROM knowledge_lifecycle_items WHERE item_key = ?", (ikey,)).fetchone()
                    if lmeta and bool(lmeta["protected"]):
                        return {"ok": False, "error": "Protected item cannot be deleted without unprotecting first."}
                    cfg = self.get_config()
                    q_until = (datetime.now(WIB) + timedelta(hours=cfg["quarantine_hours"])).isoformat(timespec="seconds")
                    if item_type == "fact":
                        row = conn.execute("SELECT * FROM personal_facts WHERE id = ?", (int(item_id),)).fetchone()
                        if row:
                            fdict = dict(row)
                            est_b = len(json.dumps(fdict, default=str).encode("utf-8"))
                            conn.execute("UPDATE personal_facts SET status = 'archived', updated_at = ? WHERE id = ?", (now_str, int(item_id)))
                            conn.execute(
                                """
                                INSERT OR REPLACE INTO knowledge_quarantine
                                    (item_key, item_type, item_id, title_preview, previous_level, previous_state, reason, quarantined_at, quarantine_until, payload_json, estimated_bytes, status)
                                VALUES (?, 'fact', ?, ?, 4, 'pending_review', 'user_approved_quarantine', ?, ?, ?, ?, 'quarantined')
                                """,
                                (ikey, item_id, str(fdict.get("fact") or "")[:140], now_str, q_until, json.dumps(fdict, default=str), est_b),
                            )
                    conn.execute("UPDATE knowledge_review_queue SET status = 'approved_quarantine', updated_at = ? WHERE item_key = ?", (now_str, ikey))
                    conn.execute("UPDATE knowledge_lifecycle_items SET state = 'quarantined', last_assessed_at = ? WHERE item_key = ?", (now_str, ikey))
                elif act == "restore":
                    qrow = conn.execute("SELECT * FROM knowledge_quarantine WHERE item_key = ? AND status = 'quarantined'", (ikey,)).fetchone()
                    if not qrow:
                        return {"ok": False, "error": "Item is not currently quarantined."}
                    if item_type == "fact":
                        conn.execute("UPDATE personal_facts SET status = 'active', updated_at = ? WHERE id = ?", (now_str, int(item_id)))
                    conn.execute("UPDATE knowledge_quarantine SET status = 'restored' WHERE item_key = ?", (ikey,))
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET state = ?, level = ?, last_assessed_at = ? WHERE item_key = ?",
                        (qrow["previous_state"], int(qrow["previous_level"]), now_str, ikey),
                    )
                    conn.execute(
                        """
                        INSERT INTO knowledge_cleanup_log
                            (item_key, item_type, item_id, action, level, reason, bytes_reclaimed, actor, created_at)
                        VALUES (?, ?, ?, 'restored_from_quarantine', ?, 'user_restore', 0, 'user', ?)
                        """,
                        (ikey, item_type, item_id, int(qrow["previous_level"]), now_str),
                    )
                elif act == "set_level" and level in {1, 2, 3, 4, 5}:
                    conn.execute(
                        "UPDATE knowledge_lifecycle_items SET level = ?, protected = ?, last_assessed_at = ? WHERE item_key = ?",
                        (level, 1 if level == 1 else 0, now_str, ikey),
                    )
                else:
                    return {"ok": False, "error": f"Unsupported action '{action}'"}

        return {"ok": True, "item_key": ikey, "action": act}

    # -- Overview & Visibility ------------------------------------------------

    def get_overview(self) -> dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                active_facts = int(conn.execute("SELECT COUNT(*) FROM personal_facts WHERE status = 'active'").fetchone()[0])
                archived_facts = int(conn.execute("SELECT COUNT(*) FROM personal_facts WHERE status = 'archived'").fetchone()[0])
                superseded_facts = int(conn.execute("SELECT COUNT(*) FROM personal_facts WHERE status IN ('superseded', 'corrected')").fetchone()[0])
                pending_reviews = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM knowledge_review_queue WHERE status = 'pending' ORDER BY review_deadline ASC LIMIT 30"
                    ).fetchall()
                ]
                quarantined_items = [
                    {k: r[k] for k in r.keys() if k != "payload_json"}
                    for r in conn.execute(
                        "SELECT * FROM knowledge_quarantine WHERE status = 'quarantined' ORDER BY quarantine_until ASC LIMIT 30"
                    ).fetchall()
                ]
                cleanup_log = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM knowledge_cleanup_log ORDER BY id DESC LIMIT 25"
                    ).fetchall()
                ]
                purged_stats = conn.execute(
                    "SELECT COUNT(*) AS cnt, COALESCE(SUM(bytes_reclaimed), 0) AS bytes FROM knowledge_cleanup_log WHERE action = 'permanent_purge'"
                ).fetchone()
                dist_rows = conn.execute(
                    "SELECT level, COUNT(*) AS cnt FROM knowledge_lifecycle_items WHERE state != 'deleted_tombstone' GROUP BY level"
                ).fetchall()

        distribution = {LIFECYCLE_LEVELS[i]: 0 for i in range(1, 6)}
        for r in dist_rows:
            lvl = int(r["level"])
            if lvl in LIFECYCLE_LEVELS:
                distribution[LIFECYCLE_LEVELS[lvl]] = int(r["cnt"])

        return {
            "ok": True,
            "counts": {
                "active_knowledge": active_facts,
                "archived_knowledge": archived_facts,
                "superseded_knowledge": superseded_facts,
                "pending_review": len(pending_reviews),
                "quarantined": len(quarantined_items),
                "automatically_cleaned": int(purged_stats["cnt"] or 0),
                "estimated_bytes_reclaimed": int(purged_stats["bytes"] or 0),
            },
            "classification_distribution": distribution,
            "pending_reviews": pending_reviews,
            "quarantined_items": quarantined_items,
            "recent_cleanup_activity": cleanup_log,
            "config": self.get_config(),
        }
