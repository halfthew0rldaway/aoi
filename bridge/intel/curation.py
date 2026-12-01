"""Automated Knowledge Curation, Hybrid Double Verification & Human-Approved Removal.

Domain module belonging to ``bridge/intel/`` (never imports ``friday_api`` or ``api.*``).
Coordinates deterministic Stage A evaluation, semantic/evidence Stage B verification,
persistent human-in-the-loop review queue, tombstones, and safe multi-store permanent removal.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from intel.catalog import (
    CATEGORIES,
    CATEGORY_TTL_DAYS,
    LIFECYCLE_CLASSES,
    NON_EXPIRING_LIFECYCLE_CLASSES,
    WIB,
    _jaccard,
    _now_wib,
    _now_wib_str,
    _tokenize,
)

RECOMMENDATIONS: tuple[str, ...] = (
    "RETAIN",
    "REFRESH",
    "VERIFY",
    "MERGE",
    "CONSOLIDATE",
    "ARCHIVE",
    "QUARANTINE",
    "PROTECT",
    "REMOVE_CANDIDATE",
)

DECISION_STATUSES: tuple[str, ...] = (
    "pending",
    "approved",
    "rejected",
    "deferred",
    "executed",
    "failed",
    "stale",
    "superseded",
)

# Default inferred durability when a node & its category are still 'unclassified'
CATEGORY_DEFAULT_DURABILITY: dict[str, str] = {
    "weather_commute": "temporary_intel",
    "crypto": "temporary_intel",
    "gold_markets": "temporary_intel",
    "gaming": "temporary_intel",
    "indonesia_politics": "temporary_intel",
    "indonesia_tech": "temporary_intel",
    "campus": "personal",
    "silicon": "durable_technical",
    "ai_ml": "durable_technical",
    "infra_security": "durable_technical",
    "dev_tools": "durable_technical",
}

PERSONAL_PROJECT_KEYWORDS = (
    "rx 9070",
    "7800x3d",
    "am5",
    "b650",
    "kulon",
    "bekasi",
    "cikarang",
    "pekayon",
    "campus",
    "kuliah",
    "jadwal",
    "aoi",
    "friday",
    "openclaw",
    "fastapi",
    "qdrant",
    "tailscale",
    "fedora",
    "linux",
)

_PRIORITY_RANK: dict[str, int] = {
    "REMOVE_CANDIDATE": 1,
    "QUARANTINE": 2,
    "MERGE": 3,
    "CONSOLIDATE": 4,
    "ARCHIVE": 5,
    "REFRESH": 6,
    "VERIFY": 7,
    "PROTECT": 8,
    "RETAIN": 9,
}


def hash_fingerprint(value: str) -> str:
    """Return a compact, non-reversible SHA-256 hex digest for tombstone/staleness checks."""
    normalized = re.sub(r"\s+", " ", (value or "").strip().lower())
    return hashlib.sha256(normalized.encode("utf-8", errors="ignore")).hexdigest()[:32]


def compute_node_content_hash(title: str, summary: str, key_facts: list[Any] | None = None) -> str:
    facts_text = ""
    if key_facts:
        parts = []
        for item in key_facts:
            if isinstance(item, dict):
                parts.append(str(item.get("fact") or ""))
            else:
                parts.append(str(item))
        facts_text = "|".join(sorted(p.strip().lower() for p in parts if p.strip()))
    payload = f"{(title or '').strip().lower()}||{(summary or '').strip().lower()}||{facts_text}"
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()[:32]


def parse_wib_timestamp(raw: str | None) -> datetime | None:
    if not raw:
        return None
    cleaned = str(raw).strip().replace(" WIB", "")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=WIB)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(cleaned)
        return dt if dt.tzinfo else dt.replace(tzinfo=WIB)
    except ValueError:
        return None


def ensure_curation_schema(conn: sqlite3.Connection) -> None:
    """Idempotently add curation, tombstone, audit, and run tables plus node columns."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS knowledge_curation_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id INTEGER NOT NULL UNIQUE,
            recommendation TEXT NOT NULL,
            decision_status TEXT NOT NULL DEFAULT 'pending',
            stage_a_json TEXT NOT NULL DEFAULT '{}',
            stage_b_json TEXT NOT NULL DEFAULT '{}',
            reason TEXT NOT NULL DEFAULT '',
            evidence_json TEXT NOT NULL DEFAULT '[]',
            conflicting_node_ids_json TEXT NOT NULL DEFAULT '[]',
            superseding_node_id INTEGER,
            dependencies_json TEXT NOT NULL DEFAULT '{}',
            estimated_impact TEXT NOT NULL DEFAULT '',
            node_content_hash TEXT NOT NULL DEFAULT '',
            node_updated_ts REAL NOT NULL DEFAULT 0,
            evaluated_at TEXT NOT NULL,
            evaluated_ts REAL NOT NULL,
            reviewed_at TEXT,
            reviewed_by TEXT,
            review_note TEXT NOT NULL DEFAULT '',
            override_action TEXT,
            execution_result_json TEXT NOT NULL DEFAULT '{}',
            retry_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_curation_queue_status_rec
            ON knowledge_curation_queue(decision_status, recommendation, evaluated_ts DESC);

        CREATE TABLE IF NOT EXISTS knowledge_tombstones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_node_id INTEGER NOT NULL,
            topic_key_hash TEXT NOT NULL,
            title_hash TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            url_hashes_json TEXT NOT NULL DEFAULT '[]',
            category TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL DEFAULT 'owner',
            removed_at TEXT NOT NULL,
            removed_ts REAL NOT NULL,
            reconciliation_status TEXT NOT NULL DEFAULT 'complete',
            storage_results_json TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX IF NOT EXISTS idx_tombstones_hashes
            ON knowledge_tombstones(topic_key_hash, content_hash, title_hash);

        CREATE TABLE IF NOT EXISTS knowledge_curation_runs (
            run_id TEXT PRIMARY KEY,
            mode TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            nodes_scanned INTEGER NOT NULL DEFAULT 0,
            stage_b_evaluated INTEGER NOT NULL DEFAULT 0,
            llm_calls INTEGER NOT NULL DEFAULT 0,
            counts_json TEXT NOT NULL DEFAULT '{}',
            summary TEXT NOT NULL DEFAULT '',
            dry_run INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS knowledge_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            action TEXT NOT NULL,
            node_id INTEGER,
            actor TEXT NOT NULL DEFAULT 'owner',
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            created_ts REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_knowledge_audit_ts
            ON knowledge_audit_log(created_ts DESC);
        """
    )

    existing_cols = {
        str(row["name"]) for row in conn.execute("PRAGMA table_info(canonical_nodes)").fetchall()
    }
    migrations = [
        ("content_hash", "ALTER TABLE canonical_nodes ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''"),
        ("superseded_by", "ALTER TABLE canonical_nodes ADD COLUMN superseded_by INTEGER"),
        ("last_evaluated_ts", "ALTER TABLE canonical_nodes ADD COLUMN last_evaluated_ts REAL NOT NULL DEFAULT 0"),
        ("last_recommendation", "ALTER TABLE canonical_nodes ADD COLUMN last_recommendation TEXT NOT NULL DEFAULT ''"),
        ("quarantine_reason", "ALTER TABLE canonical_nodes ADD COLUMN quarantine_reason TEXT NOT NULL DEFAULT ''"),
    ]
    for col, ddl in migrations:
        if col not in existing_cols:
            conn.execute(ddl)


class CurationEngine:
    """Automated curation, hybrid verification, human review queue & coordinated removal."""

    def __init__(self, intel_engine: Any) -> None:
        self.intel = intel_engine

    # ── Tombstone / Re-ingestion Protection ──────────────────────────────────

    def is_tombstoned(
        self,
        *,
        topic_key: str = "",
        title: str = "",
        content_hash: str = "",
        source_urls: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Return matching tombstone metadata if rejected/removed content is re-ingested."""
        tk_hash = hash_fingerprint(topic_key) if topic_key else ""
        t_hash = hash_fingerprint(title) if title else ""
        c_hash = (content_hash or "").strip()
        url_hashes = {hash_fingerprint(u) for u in (source_urls or []) if u}

        conn = self.intel._connect()
        try:
            clauses = []
            params: list[Any] = []
            if tk_hash:
                clauses.append("topic_key_hash = ?")
                params.append(tk_hash)
            if c_hash:
                clauses.append("content_hash = ?")
                params.append(c_hash)
            if t_hash:
                clauses.append("title_hash = ?")
                params.append(t_hash)
            if clauses:
                row = conn.execute(
                    f"SELECT * FROM knowledge_tombstones WHERE {' OR '.join(clauses)} ORDER BY id DESC LIMIT 1",
                    params,
                ).fetchone()
                if row:
                    return dict(row)
            if url_hashes:
                rows = conn.execute(
                    "SELECT id, original_node_id, url_hashes_json, reason, removed_at FROM knowledge_tombstones WHERE url_hashes_json != '[]' ORDER BY id DESC LIMIT 500"
                ).fetchall()
                for row in rows:
                    try:
                        stored = set(json.loads(row["url_hashes_json"] or "[]"))
                    except Exception:
                        stored = set()
                    if stored and (stored & url_hashes):
                        return dict(row)
            return None
        finally:
            conn.close()

    # ── Accurate Knowledge Inventory ─────────────────────────────────────────

    def get_accurate_inventory(self, *, vector_engine: Any = None) -> dict[str, Any]:
        """Return an exact, reconciled inventory of persisted knowledge across stores."""
        now_dt = _now_wib()
        now_str = _now_wib_str()
        conn = self.intel._connect()
        try:
            batch_row = conn.execute(
                "SELECT COUNT(*) AS batches, COALESCE(SUM(scanned_count), 0) AS raw_scanned, COALESCE(SUM(merged_count), 0) AS raw_merged FROM intel_batches"
            ).fetchone()
            seen_total = int(conn.execute("SELECT COUNT(*) FROM seen_articles").fetchone()[0])
            seen_by_status = {
                str(r["processing_status"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT processing_status, COUNT(*) AS cnt FROM seen_articles GROUP BY processing_status"
                ).fetchall()
            }

            policies = {
                str(r["category"]): {
                    "protected": bool(r["protected"]),
                    "lifecycle_class": str(r["lifecycle_class"] or "unclassified"),
                }
                for r in conn.execute(
                    "SELECT category, protected, lifecycle_class FROM intel_retention_policies"
                ).fetchall()
            }

            nodes = conn.execute("SELECT * FROM canonical_nodes").fetchall()
            fts_count = int(conn.execute("SELECT COUNT(*) FROM canonical_nodes_fts").fetchone()[0])

            # Vector ledger & optional live Qdrant stats
            ledger_keys = self.intel._vector_ledger_keys()
            ledger_snapshot = self.intel._vector_sync_ledger_snapshot()
            qdrant_reachable: bool | None = None
            qdrant_points: int | None = None
            if vector_engine is not None:
                try:
                    q_status = vector_engine.get_status()
                    qdrant_reachable = bool(q_status.get("qdrant_reachable"))
                    qdrant_points = q_status.get("qdrant_points")
                    if not ledger_keys and q_status.get("indexed_by_kind"):
                        # Fall back to live vector_engine SQLite connection if WAL was non-empty
                        vconn = vector_engine._connect_sync()
                        try:
                            ledger_keys = {
                                str(r[0])
                                for r in vconn.execute(
                                    "SELECT doc_key FROM vector_sync_state WHERE kind = 'intel_node'"
                                ).fetchall()
                            }
                        finally:
                            vconn.close()
                except Exception:
                    pass

            by_status: dict[str, int] = {}
            by_category: dict[str, int] = {}
            by_lifecycle: dict[str, int] = {}
            active_count = 0
            stale_count = 0
            expired_count = 0
            archived_count = 0
            quarantined_count = 0
            verified_count = 0
            unverified_count = 0
            protected_count = 0
            superseded_count = 0
            indexed_count = 0
            unindexed_count = 0
            index_eligible_count = 0
            index_ineligible_count = 0
            title_counts: dict[str, int] = {}

            for r in nodes:
                nid = int(r["id"])
                status = str(r["status"] or "candidate")
                cat = str(r["category"] or "uncategorized")
                by_status[status] = by_status.get(status, 0) + 1
                by_category[cat] = by_category.get(cat, 0) + 1

                pol = policies.get(cat, {"protected": False, "lifecycle_class": "unclassified"})
                eff_lc = str(r["lifecycle_class"] or "unclassified")
                if eff_lc == "unclassified" and pol["lifecycle_class"] != "unclassified":
                    eff_lc = pol["lifecycle_class"]
                by_lifecycle[eff_lc] = by_lifecycle.get(eff_lc, 0) + 1

                if status == "verified":
                    verified_count += 1
                elif status != "archived":
                    unverified_count += 1

                if status == "archived":
                    archived_count += 1
                elif status == "quarantined":
                    quarantined_count += 1

                is_prot = bool(r["is_pinned"]) or bool(r["is_protected"]) or bool(pol["protected"])
                if is_prot:
                    protected_count += 1

                if r["superseded_by"] is not None:
                    superseded_count += 1

                ttl_dt = parse_wib_timestamp(r["ttl_expires_at"])
                is_expired = ttl_dt is not None and ttl_dt < now_dt
                if is_expired:
                    expired_count += 1
                if status not in {"archived", "quarantined"}:
                    if is_expired and eff_lc not in NON_EXPIRING_LIFECYCLE_CLASSES:
                        stale_count += 1
                    else:
                        active_count += 1

                norm_title = re.sub(r"\s+", " ", str(r["title"] or "").strip().lower())
                if norm_title:
                    title_counts[norm_title] = title_counts.get(norm_title, 0) + 1

                is_indexed = f"intel_node:{nid}" in ledger_keys
                if is_indexed:
                    indexed_count += 1
                else:
                    unindexed_count += 1

                # Indexing eligibility: active, non-archived, non-quarantined, non-superseded,
                # and either durable/protected/verified/personally-relevant or fresh temporary intel
                inferred_dur = (
                    eff_lc
                    if eff_lc != "unclassified"
                    else CATEGORY_DEFAULT_DURABILITY.get(cat, "temporary_intel")
                )
                eligible = (
                    status not in {"archived", "quarantined"}
                    and r["superseded_by"] is None
                    and (
                        is_prot
                        or inferred_dur in NON_EXPIRING_LIFECYCLE_CLASSES
                        or not is_expired
                    )
                )
                if eligible:
                    index_eligible_count += 1
                else:
                    index_ineligible_count += 1

            duplicate_title_groups = sum(1 for c in title_counts.values() if c > 1)
            duplicate_extra_nodes = sum(c - 1 for c in title_counts.values() if c > 1)

            queue_counts = {
                str(r["recommendation"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT recommendation, COUNT(*) AS cnt FROM knowledge_curation_queue WHERE decision_status = 'pending' GROUP BY recommendation"
                ).fetchall()
            }
            pending_total = sum(queue_counts.values())
            pending_removal = queue_counts.get("REMOVE_CANDIDATE", 0)

            tombstone_total = int(conn.execute("SELECT COUNT(*) FROM knowledge_tombstones").fetchone()[0])
            tombstone_partial = int(
                conn.execute(
                    "SELECT COUNT(*) FROM knowledge_tombstones WHERE reconciliation_status != 'complete'"
                ).fetchone()[0]
            )
            usage_rows = conn.execute(
                "SELECT event_type, COUNT(*) AS cnt, COUNT(DISTINCT node_id) AS nodes FROM knowledge_usage_events GROUP BY event_type"
            ).fetchall()
            usage_summary = {
                str(r["event_type"]): {"count": int(r["cnt"]), "distinct_nodes": int(r["nodes"])}
                for r in usage_rows
            }
        finally:
            conn.close()

        return {
            "checked_at": now_str,
            "raw_feed_items_scanned": int(batch_row["raw_scanned"] if batch_row else 0),
            "crawl_batches": int(batch_row["batches"] if batch_row else 0),
            "unique_articles": seen_total,
            "articles_by_status": seen_by_status,
            "canonical_nodes": {
                "total": len(nodes),
                "verified": verified_count,
                "unverified": unverified_count,
                "active": active_count,
                "stale": stale_count,
                "expired": expired_count,
                "archived": archived_count,
                "quarantined": quarantined_count,
                "protected": protected_count,
                "superseded": superseded_count,
                "duplicate_title_groups": duplicate_title_groups,
                "duplicate_extra_nodes": duplicate_extra_nodes,
                "by_status": by_status,
                "by_category": by_category,
                "by_lifecycle_class": by_lifecycle,
            },
            "indexing": {
                "fts_indexed": fts_count,
                "vector_indexed": indexed_count,
                "vector_unindexed": unindexed_count,
                "vector_index_eligible": index_eligible_count,
                "vector_index_ineligible": index_ineligible_count,
                "vector_sync_ledger_known": bool(ledger_snapshot.get("known") or bool(ledger_keys)),
                "qdrant_reachable": qdrant_reachable,
                "qdrant_points_count": qdrant_points,
            },
            "review_queue": {
                "pending_total": pending_total,
                "pending_removal_candidates": pending_removal,
                "by_recommendation": queue_counts,
            },
            "tombstones": {
                "total": tombstone_total,
                "partial_reconciliation": tombstone_partial,
            },
            "usage_telemetry": usage_summary,
        }

    # ── Stage A: Deterministic Multi-Criteria Evaluation ─────────────────────

    def _load_evaluation_context(self, conn: sqlite3.Connection) -> dict[str, Any]:
        now_dt = _now_wib()
        now_ts = time.time()
        policies = {
            str(r["category"]): {
                "protected": bool(r["protected"]),
                "lifecycle_class": str(r["lifecycle_class"] or "unclassified"),
            }
            for r in conn.execute(
                "SELECT category, protected, lifecycle_class FROM intel_retention_policies"
            ).fetchall()
        }
        affinities = {
            str(r["category"]): float(r["score"] or 0.0)
            for r in conn.execute("SELECT category, score FROM topic_affinity").fetchall()
        }
        watchlists = [
            str(r["pattern"] or "").lower()
            for r in conn.execute("SELECT pattern FROM watchlists WHERE enabled = 1").fetchall()
            if r["pattern"]
        ]
        hw_patterns = [
            str(r["pattern"] or "").lower()
            for r in conn.execute("SELECT pattern FROM hardware_targets").fetchall()
            if r["pattern"]
        ]
        feed_health = {
            str(r["feed_id"]): {
                "trust_score": float(r["trust_score"] or 0.7),
                "consecutive_failures": int(r["consecutive_failures"] or 0),
                "last_status": str(r["last_status"] or "ready"),
            }
            for r in conn.execute(
                "SELECT feed_id, trust_score, consecutive_failures, last_status FROM feed_breakers"
            ).fetchall()
        }

        usage_by_node: dict[int, dict[str, Any]] = {}
        for r in conn.execute(
            """
            SELECT node_id, event_type, COUNT(*) AS cnt, MAX(created_ts) AS last_ts
            FROM knowledge_usage_events
            GROUP BY node_id, event_type
            """
        ).fetchall():
            nid = int(r["node_id"])
            bucket = usage_by_node.setdefault(
                nid,
                {
                    "retrieved": 0,
                    "context_included": 0,
                    "cited": 0,
                    "applied": 0,
                    "helpful_feedback": 0,
                    "task_success": 0,
                    "irrelevant_retrieval": 0,
                    "last_used_ts": 0.0,
                },
            )
            etype = str(r["event_type"])
            if etype in bucket:
                bucket[etype] = int(r["cnt"])
            bucket["last_used_ts"] = max(float(bucket["last_used_ts"]), float(r["last_ts"] or 0.0))

        # Index all active nodes for exact duplicate / supersession detection
        all_rows = conn.execute(
            """
            SELECT id, topic_key, category, title, summary, key_facts_json, sources_json,
                   status, confidence, corroboration_count, created_ts, updated_ts,
                   is_pinned, is_protected, content_hash, superseded_by
            FROM canonical_nodes
            WHERE status != 'archived'
            """
        ).fetchall()

        by_norm_title: dict[str, list[dict[str, Any]]] = {}
        by_content_hash: dict[str, list[dict[str, Any]]] = {}
        by_category_tokens: dict[str, list[tuple[int, set[str], dict[str, Any]]]] = {}

        for r in all_rows:
            nid = int(r["id"])
            title = str(r["title"] or "")
            summary = str(r["summary"] or "")
            try:
                kf = json.loads(r["key_facts_json"] or "[]")
            except Exception:
                kf = []
            try:
                srcs = json.loads(r["sources_json"] or "[]")
            except Exception:
                srcs = []
            chash = str(r["content_hash"] or "") or compute_node_content_hash(title, summary, kf)
            norm_t = re.sub(r"\s+", " ", title.strip().lower())
            meta = {
                "id": nid,
                "topic_key": str(r["topic_key"] or ""),
                "category": str(r["category"] or ""),
                "title": title,
                "status": str(r["status"] or "candidate"),
                "confidence": float(r["confidence"] or 0.6),
                "corroboration_count": int(r["corroboration_count"] or 1),
                "source_count": len(srcs),
                "key_fact_count": len(kf),
                "updated_ts": float(r["updated_ts"] or 0.0),
                "is_pinned": bool(r["is_pinned"]),
                "is_protected": bool(r["is_protected"]),
                "content_hash": chash,
            }
            if norm_t:
                by_norm_title.setdefault(norm_t, []).append(meta)
            by_content_hash.setdefault(chash, []).append(meta)
            by_category_tokens.setdefault(meta["category"], []).append(
                (nid, _tokenize(f"{title} {summary[:240]}"), meta)
            )

        vector_keys = self.intel._vector_ledger_keys()

        return {
            "now_dt": now_dt,
            "now_ts": now_ts,
            "policies": policies,
            "affinities": affinities,
            "watchlists": watchlists,
            "hw_patterns": hw_patterns,
            "feed_health": feed_health,
            "usage_by_node": usage_by_node,
            "by_norm_title": by_norm_title,
            "by_content_hash": by_content_hash,
            "by_category_tokens": by_category_tokens,
            "vector_keys": vector_keys,
        }

    def _pick_stronger_canonical(self, peers: list[dict[str, Any]]) -> dict[str, Any]:
        return max(
            peers,
            key=lambda p: (
                1 if (p["is_pinned"] or p["is_protected"]) else 0,
                1 if p["status"] == "verified" else 0,
                p["corroboration_count"],
                p["source_count"],
                p["key_fact_count"],
                p["updated_ts"],
                -p["id"],
            ),
        )

    def evaluate_node_stage_a(
        self,
        node: dict[str, Any],
        ctx: dict[str, Any],
    ) -> dict[str, Any]:
        """Deterministic, explainable multi-criteria evaluation (Stage A)."""
        nid = int(node["id"])
        category = str(node.get("category") or "")
        status = str(node.get("status") or "candidate")
        title = str(node.get("title") or "")
        summary = str(node.get("summary") or "")
        key_facts = list(node.get("key_facts") or [])
        sources = list(node.get("sources") or [])
        related_entities = list(node.get("related_entities") or [])
        personal_rel_text = str(node.get("personal_relevance") or "")
        corroboration = int(node.get("corroboration_count") or 1)
        confidence = float(node.get("confidence") or 0.6)
        now_dt: datetime = ctx["now_dt"]
        now_ts: float = ctx["now_ts"]

        pol = ctx["policies"].get(category, {"protected": False, "lifecycle_class": "unclassified"})
        is_pinned = bool(node.get("is_pinned"))
        is_protected = bool(node.get("is_protected"))
        cat_protected = bool(pol["protected"])
        effective_protected = is_pinned or is_protected or cat_protected

        explicit_lc = str(node.get("lifecycle_class") or "unclassified")
        if explicit_lc == "unclassified" and pol["lifecycle_class"] != "unclassified":
            explicit_lc = pol["lifecycle_class"]
        inferred_durability = (
            explicit_lc
            if explicit_lc != "unclassified"
            else CATEGORY_DEFAULT_DURABILITY.get(category, "temporary_intel")
        )

        # Temporal freshness
        created_ts = float(node.get("created_ts") or now_ts)
        updated_ts = float(node.get("updated_ts") or created_ts)
        age_days = max(0.0, (now_ts - created_ts) / 86400.0)
        ttl_dt = parse_wib_timestamp(node.get("ttl_expires_at"))
        ttl_expired = ttl_dt is not None and ttl_dt < now_dt
        days_past_ttl = (
            max(0.0, (now_dt - ttl_dt).total_seconds() / 86400.0) if (ttl_dt and ttl_expired) else 0.0
        )

        # Source integrity
        valid_sources = [s for s in sources if isinstance(s, dict) and str(s.get("url") or "").startswith(("http://", "https://"))]
        trust_scores = [float(s.get("trust_score") or 0.65) for s in sources if isinstance(s, dict)]
        max_source_trust = max(trust_scores) if trust_scores else 0.0
        has_sources = len(valid_sources) > 0
        summary_len = len(summary.strip())

        # Personal & project relevance
        blob = f"{title} {summary} {personal_rel_text}".lower()
        matched_keywords = [kw for kw in PERSONAL_PROJECT_KEYWORDS if kw in blob]
        matched_watchlists = [p for p in ctx["watchlists"] if p and p in blob]
        matched_hw = [p for p in ctx["hw_patterns"] if p and p in blob]
        affinity = float(ctx["affinities"].get(category, 0.0))
        project_relevant = bool(matched_keywords or matched_watchlists or matched_hw)

        # Usage telemetry
        usage = ctx["usage_by_node"].get(
            nid,
            {
                "retrieved": 0,
                "context_included": 0,
                "cited": 0,
                "applied": 0,
                "helpful_feedback": 0,
                "task_success": 0,
                "irrelevant_retrieval": 0,
                "last_used_ts": 0.0,
            },
        )
        applied_total = int(usage["cited"]) + int(usage["applied"]) + int(usage["helpful_feedback"]) + int(usage["task_success"])
        retrieved_total = int(usage["retrieved"]) + int(usage["context_included"])
        irrelevant_total = int(usage["irrelevant_retrieval"])

        # Exact duplication & semantic-token overlap within category
        chash = str(node.get("content_hash") or "") or compute_node_content_hash(title, summary, key_facts)
        norm_title = re.sub(r"\s+", " ", title.strip().lower())
        exact_peers = [p for p in ctx["by_content_hash"].get(chash, []) if p["id"] != nid]
        title_peers = [p for p in ctx["by_norm_title"].get(norm_title, []) if p["id"] != nid]
        dup_peers_map = {p["id"]: p for p in (exact_peers + title_peers)}
        dup_peers = list(dup_peers_map.values())

        superseding_node: dict[str, Any] | None = None
        if dup_peers:
            strongest = self._pick_stronger_canonical(
                dup_peers
                + [
                    {
                        "id": nid,
                        "topic_key": str(node.get("topic_key") or ""),
                        "category": category,
                        "title": title,
                        "status": status,
                        "confidence": confidence,
                        "corroboration_count": corroboration,
                        "source_count": len(sources),
                        "key_fact_count": len(key_facts),
                        "updated_ts": updated_ts,
                        "is_pinned": is_pinned,
                        "is_protected": is_protected,
                        "content_hash": chash,
                    }
                ]
            )
            if strongest["id"] != nid:
                superseding_node = strongest

        # Near-duplicate / consolidation candidates via token Jaccard in same category
        related_cluster_ids: list[int] = []
        if not superseding_node:
            my_tokens = _tokenize(f"{title} {summary[:240]}")
            for peer_id, peer_tokens, peer_meta in ctx["by_category_tokens"].get(category, []):
                if peer_id == nid or peer_id in dup_peers_map:
                    continue
                sim = _jaccard(my_tokens, peer_tokens)
                if sim >= 0.52:
                    related_cluster_ids.append(peer_id)
                    if sim >= 0.72 and superseding_node is None:
                        strongest = self._pick_stronger_canonical(
                            [
                                peer_meta,
                                {
                                    "id": nid,
                                    "topic_key": str(node.get("topic_key") or ""),
                                    "category": category,
                                    "title": title,
                                    "status": status,
                                    "confidence": confidence,
                                    "corroboration_count": corroboration,
                                    "source_count": len(sources),
                                    "key_fact_count": len(key_facts),
                                    "updated_ts": updated_ts,
                                    "is_pinned": is_pinned,
                                    "is_protected": is_protected,
                                    "content_hash": chash,
                                },
                            ]
                        )
                        if strongest["id"] == peer_id:
                            superseding_node = peer_meta
                if len(related_cluster_ids) >= 6:
                    break

        # Contradictions / conflicts
        metrics = node.get("metrics") if isinstance(node.get("metrics"), dict) else {}
        conflict_note = str(metrics.get("conflict_note") or "")
        is_contested = status == "contested" or bool(conflict_note)

        # Dependencies
        dependencies = {
            "vector_indexed": f"intel_node:{nid}" in ctx["vector_keys"],
            "related_entities": related_entities[:10],
            "source_count": len(sources),
            "key_fact_count": len(key_facts),
            "watchlist_matches": matched_watchlists[:5],
            "hardware_target_matches": matched_hw[:5],
        }

        criteria = {
            "factual_validity": {
                "status": status,
                "corroboration_count": corroboration,
                "confidence": round(confidence, 3),
                "has_conflict": is_contested,
            },
            "source_integrity": {
                "valid_url_count": len(valid_sources),
                "max_trust_score": round(max_source_trust, 3),
                "summary_chars": summary_len,
            },
            "temporal_freshness": {
                "age_days": round(age_days, 2),
                "ttl_expires_at": node.get("ttl_expires_at"),
                "ttl_expired": ttl_expired,
                "days_past_ttl": round(days_past_ttl, 2),
            },
            "information_durability": {
                "explicit_lifecycle_class": explicit_lc,
                "inferred_durability": inferred_durability,
            },
            "relevance": {
                "project_relevant": project_relevant,
                "matched_keywords": matched_keywords[:5],
                "matched_watchlists": matched_watchlists[:5],
                "matched_hardware_targets": matched_hw[:5],
                "category_affinity": round(affinity, 3),
            },
            "usage_telemetry": usage,
            "redundancy": {
                "exact_duplicate_ids": [p["id"] for p in exact_peers[:5]],
                "title_duplicate_ids": [p["id"] for p in title_peers[:5]],
                "near_duplicate_ids": related_cluster_ids[:5],
                "superseding_node_id": superseding_node["id"] if superseding_node else None,
            },
            "protection": {
                "is_pinned": is_pinned,
                "is_protected": is_protected,
                "category_protected": cat_protected,
            },
        }

        # ── Explainable Decision Tree (never uses zero-usage or expired-TTL alone to delete) ──
        evidence: list[str] = []
        needs_stage_b = False
        estimated_impact = "Low impact."

        if effective_protected:
            recommendation = "PROTECT"
            reason = (
                node.get("protection_reason")
                or "Node is pinned, explicitly protected, or belongs to a protected category."
            )
            evidence.append(f"Protected flags: pinned={is_pinned}, protected={is_protected}, category_protected={cat_protected}.")
            estimated_impact = "No removal allowed while protected."
        elif status == "archived":
            recommendation = "ARCHIVE"
            reason = "Node is already reversibly archived."
            evidence.append(f"Archived at {node.get('archived_at') or 'unknown'}.")
        elif is_contested or status == "quarantined":
            recommendation = "QUARANTINE"
            reason = (
                f"Conflicting or contested evidence detected ({conflict_note})."
                if conflict_note
                else "Node is marked contested/quarantined and requires verification before use."
            )
            evidence.append(f"Status={status}, corroboration={corroboration}, conflict_note={conflict_note or 'none'}.")
            needs_stage_b = True
            estimated_impact = "Excludes unreliable claim from default retrieval until resolved."
        elif exact_peers and superseding_node is not None and not project_relevant and applied_total == 0:
            # Exact content hash duplicate with a stronger canonical record and no unique usage
            recommendation = "REMOVE_CANDIDATE"
            reason = (
                f"Exact content duplicate of stronger canonical node #{superseding_node['id']} "
                f"('{superseding_node['title'][:70]}') with no unique usage."
            )
            evidence.append(f"Exact content_hash match ({chash[:12]}) with node #{superseding_node['id']}.")
            evidence.append(
                f"Superseding node has status={superseding_node['status']}, "
                f"corroboration={superseding_node['corroboration_count']}, sources={superseding_node['source_count']}."
            )
            needs_stage_b = True
            estimated_impact = f"Removes redundant copy; canonical facts remain in node #{superseding_node['id']}."
        elif not has_sources and summary_len < 45 and not key_facts and applied_total == 0 and not project_relevant:
            recommendation = "REMOVE_CANDIDATE"
            reason = "Empty or broken stub record with no valid source URL, no key facts, and minimal summary."
            evidence.append(f"valid_urls=0, summary_chars={summary_len}, key_facts=0.")
            needs_stage_b = True
            estimated_impact = "Removes non-substantive stub record with zero provenance."
        elif superseding_node is not None:
            recommendation = "MERGE"
            reason = (
                f"Redundant with stronger canonical node #{superseding_node['id']} "
                f"('{superseding_node['title'][:70]}'); merge to preserve unique provenance and facts."
            )
            evidence.append(f"Matched stronger canonical node #{superseding_node['id']} via title/semantic overlap.")
            needs_stage_b = True
            estimated_impact = f"Merges {len(sources)} source(s) and {len(key_facts)} key fact(s) into #{superseding_node['id']}."
        elif len(related_cluster_ids) >= 3:
            recommendation = "CONSOLIDATE"
            reason = (
                f"Part of a dense {len(related_cluster_ids) + 1}-node cluster in '{category}' "
                "with high lexical overlap; candidate for structured consolidation."
            )
            evidence.append(f"Cluster peer IDs: {related_cluster_ids[:5]}.")
            needs_stage_b = True
            estimated_impact = "Compresses overlapping entries while preserving provenance."
        elif ttl_expired:
            if inferred_durability == "temporary_intel":
                if days_past_ttl >= 7 and applied_total == 0 and not project_relevant and corroboration <= 1:
                    recommendation = "ARCHIVE"
                    reason = (
                        f"Expired temporary intelligence ({days_past_ttl:.1f}d past TTL) in '{category}' "
                        "with no active project link; recommend reversible archival."
                    )
                    evidence.append(f"TTL expired at {node.get('ttl_expires_at')}; inferred_durability=temporary_intel.")
                    estimated_impact = "Reversible archival; removes from active context while preserving history."
                elif project_relevant or applied_total > 0:
                    recommendation = "REFRESH"
                    reason = (
                        f"Expired temporary intelligence ({days_past_ttl:.1f}d past TTL) that remains "
                        "relevant to projects/usage; refresh with current sources."
                    )
                    evidence.append(f"Project relevant={project_relevant}, applied={applied_total}, expired={days_past_ttl:.1f}d.")
                    estimated_impact = "Marks topic for fresh re-crawl."
                else:
                    recommendation = "ARCHIVE"
                    reason = (
                        f"Temporary intelligence in '{category}' passed its TTL ({node.get('ttl_expires_at')}); "
                        "reversible archival recommended."
                    )
                    evidence.append(f"TTL expired ({days_past_ttl:.1f}d past); reversible archive preserves provenance.")
                    estimated_impact = "Reversible archival from default retrieval."
            else:
                # Durable/personal/historical expired TTL NEVER triggers deletion
                recommendation = "REFRESH"
                reason = (
                    f"Durable/personal knowledge ('{inferred_durability}') passed freshness TTL; "
                    "keep retrievable and refresh when newer evidence appears."
                )
                evidence.append(f"TTL expired at {node.get('ttl_expires_at')}, but durability={inferred_durability}.")
                estimated_impact = "Retains historical access; flags for freshness check."
        elif irrelevant_total >= 3 and applied_total == 0 and not project_relevant:
            recommendation = "ARCHIVE"
            reason = (
                f"Retrieved {retrieved_total} times with {irrelevant_total} irrelevant-retrieval signals "
                "and zero citations/applications; recommend reversible archival."
            )
            evidence.append(f"irrelevant_retrieval={irrelevant_total}, applied={applied_total}.")
            needs_stage_b = True
            estimated_impact = "Reduces retrieval noise; reversible."
        elif status == "candidate" and (not has_sources or max_source_trust < 0.70) and corroboration <= 1:
            recommendation = "VERIFY"
            reason = "Unverified single-source candidate with low/missing source trust; needs verification."
            evidence.append(f"status=candidate, valid_urls={len(valid_sources)}, max_trust={max_source_trust:.2f}.")
            estimated_impact = "Flags for corroboration without deleting."
        elif (
            inferred_durability == "personal"
            or (project_relevant and (matched_hw or matched_watchlists or applied_total >= 2))
        ):
            recommendation = "PROTECT" if (applied_total >= 2 or matched_hw) else "RETAIN"
            if recommendation == "PROTECT":
                reason = "High-value personal/project knowledge (matched hardware targets or repeatedly applied)."
                evidence.append(f"hardware_matches={matched_hw}, applied={applied_total}.")
            else:
                reason = "Active, relevant knowledge within freshness window."
                evidence.append(f"Relevant to active interests/projects; durability={inferred_durability}.")
        else:
            recommendation = "RETAIN"
            reason = "Active knowledge within freshness window with no redundancy or integrity issues."
            evidence.append(
                f"status={status}, durability={inferred_durability}, valid_urls={len(valid_sources)}, age={age_days:.1f}d."
            )

        return {
            "stage": "A",
            "recommendation": recommendation,
            "reason": reason,
            "evidence": evidence,
            "criteria": criteria,
            "needs_stage_b": needs_stage_b,
            "conflicting_node_ids": [p["id"] for p in dup_peers[:5]] if is_contested else [],
            "superseding_node_id": superseding_node["id"] if superseding_node else None,
            "related_cluster_ids": related_cluster_ids[:5],
            "dependencies": dependencies,
            "estimated_impact": estimated_impact,
            "content_hash": chash,
        }

    # ── Stage B: Semantic & Evidence-Based Verification ──────────────────────

    def evaluate_node_stage_b(
        self,
        node: dict[str, Any],
        stage_a: dict[str, Any],
        *,
        vector_engine: Any = None,
        use_llm: bool = False,
    ) -> dict[str, Any]:
        """Second-stage semantic/evidence verification for uncertain or removal candidates.

        Disagreement between Stage A and Stage B escalates to QUARANTINE or VERIFY —
        never automatic deletion.
        """
        nid = int(node["id"])
        rec_a = str(stage_a["recommendation"])
        title = str(node.get("title") or "")
        summary = str(node.get("summary") or "")
        key_facts = list(node.get("key_facts") or [])
        sources = list(node.get("sources") or [])
        superseding_id = stage_a.get("superseding_node_id")

        evidence: list[str] = []
        semantic_matches: list[dict[str, Any]] = []
        unique_facts_preserved = True
        stage_b_rec = rec_a
        disagreed = False
        llm_used = False

        # 1. Claim-level comparison against superseding node if present
        if superseding_id is not None:
            sup = self.intel.get_node(int(superseding_id), include_archived=False)
            if sup is None:
                disagreed = True
                stage_b_rec = "VERIFY"
                evidence.append(f"Superseding node #{superseding_id} is no longer active; cannot confirm redundancy.")
            else:
                sup_blob = f"{sup.get('title', '')} {sup.get('summary', '')} " + " ".join(
                    str(f.get("fact") if isinstance(f, dict) else f) for f in (sup.get("key_facts") or [])
                )
                sup_tokens = _tokenize(sup_blob)
                my_tokens = _tokenize(f"{title} {summary}")
                overlap = _jaccard(my_tokens, sup_tokens)

                # Check if this node holds unique facts not present in the superseding node
                unique_fact_count = 0
                for f in key_facts:
                    ftext = str(f.get("fact") if isinstance(f, dict) else f)
                    ftoks = _tokenize(ftext)
                    if ftoks and _jaccard(ftoks, sup_tokens) < 0.35:
                        unique_fact_count += 1

                my_urls = {str(s.get("url") or "") for s in sources if isinstance(s, dict) and s.get("url")}
                sup_urls = {str(s.get("url") or "") for s in (sup.get("sources") or []) if isinstance(s, dict) and s.get("url")}
                unique_urls = my_urls - sup_urls

                evidence.append(
                    f"Claim comparison vs #{superseding_id}: token_overlap={overlap:.2f}, "
                    f"unique_facts={unique_fact_count}, unique_sources={len(unique_urls)}."
                )

                if rec_a == "REMOVE_CANDIDATE" and (unique_fact_count > 0 or unique_urls):
                    # Stage A thought it was an exact duplicate, but Stage B found unique facts or provenance!
                    unique_facts_preserved = False
                    disagreed = True
                    stage_b_rec = "MERGE"
                    evidence.append(
                        "Stage B downgrade: node has unique facts/sources not in superseding node; "
                        "recommend MERGE instead of REMOVE_CANDIDATE."
                    )
                elif rec_a == "MERGE" and overlap < 0.30:
                    disagreed = True
                    stage_b_rec = "VERIFY"
                    evidence.append(
                        "Stage B disagreement: low claim-level overlap (<0.30) with proposed merge target; "
                        "escalated to VERIFY."
                    )

        # 2. Semantic similarity cross-check via VectorRecallEngine (Qdrant + FlashRank) when reachable
        if vector_engine is not None and title:
            try:
                hits = vector_engine.search(
                    query=f"{title} {summary[:220]}",
                    limit=4,
                    kinds=["intel_node"],
                )
                for h in hits:
                    doc_key = str(h.get("doc_key") or "")
                    if doc_key == f"intel_node:{nid}":
                        continue
                    semantic_matches.append(
                        {
                            "doc_key": doc_key,
                            "title": str(h.get("title") or "")[:120],
                            "score": round(float(h.get("score") or 0.0), 4),
                        }
                    )
                if semantic_matches:
                    top = semantic_matches[0]
                    evidence.append(
                        f"Vector/rerank nearest neighbor: {top['doc_key']} (score={top['score']})."
                    )
            except Exception as exc:
                evidence.append(f"Semantic vector cross-check skipped ({type(exc).__name__}).")

        # 3. FTS5 cross-reference check for contested/stub nodes
        if rec_a in {"QUARANTINE", "REMOVE_CANDIDATE"} and title:
            try:
                fts_hits = self.intel.list_nodes(query=title[:80], limit=4)
                other_hits = [h for h in fts_hits if int(h["id"]) != nid]
                if other_hits:
                    evidence.append(
                        f"FTS5 cross-reference found {len(other_hits)} related active node(s): "
                        + ", ".join(f"#{h['id']}" for h in other_hits[:3])
                        + "."
                    )
            except Exception:
                pass

        # 4. Bounded LLM utility assessment only when explicitly enabled & uncertain
        llm_assessment: dict[str, Any] | None = None
        if use_llm and rec_a in {"REMOVE_CANDIDATE", "QUARANTINE", "MERGE"}:
            llm_assessment = self._bounded_llm_utility_check(node, stage_a, evidence)
            if llm_assessment is not None:
                llm_used = True
                llm_rec = str(llm_assessment.get("recommendation") or "")
                llm_note = str(llm_assessment.get("reason") or "")
                evidence.append(f"LLM utility review ({llm_assessment.get('model', 'router')}): {llm_rec} — {llm_note}")
                if llm_rec in RECOMMENDATIONS and llm_rec != stage_b_rec:
                    # Disagreement between deterministic/semantic and LLM -> QUARANTINE or VERIFY, never auto-delete
                    if rec_a == "REMOVE_CANDIDATE" and llm_rec != "REMOVE_CANDIDATE":
                        disagreed = True
                        stage_b_rec = "VERIFY"
                        evidence.append("Stage A vs Stage B LLM disagreement: downgraded from REMOVE_CANDIDATE to VERIFY.")

        return {
            "stage": "B",
            "verified": True,
            "stage_a_recommendation": rec_a,
            "recommendation": stage_b_rec,
            "disagreed": disagreed,
            "unique_facts_preserved": unique_facts_preserved,
            "semantic_matches": semantic_matches[:3],
            "llm_used": llm_used,
            "llm_assessment": llm_assessment,
            "evidence": evidence,
            "note": (
                "Disagreement between Stage A and Stage B escalated for human review."
                if disagreed
                else "Stage B corroborated Stage A assessment."
            ),
        }

    def _bounded_llm_utility_check(
        self,
        node: dict[str, Any],
        stage_a: dict[str, Any],
        prior_evidence: list[str],
    ) -> dict[str, Any] | None:
        """Single bounded Ariaseta utility assessment (never treated as independent factual corroboration)."""
        try:
            import httpx
            from friday_chat import resolve_provider_config

            cfg = resolve_provider_config()
            if not cfg.get("api_key") or not cfg.get("base_url"):
                return None
            model = "deepseek-v4.1-flash:fast"
            prompt = (
                "Evaluate whether this stored knowledge node should be RETAIN, REFRESH, VERIFY, MERGE, "
                "CONSOLIDATE, ARCHIVE, QUARANTINE, PROTECT, or REMOVE_CANDIDATE.\n"
                "Rules: Never recommend REMOVE_CANDIDATE solely because usage is 0 or TTL expired. "
                "Respond ONLY as JSON: {\"recommendation\": \"...\", \"reason\": \"one short sentence\"}.\n\n"
                f"Title: {str(node.get('title') or '')[:160]}\n"
                f"Category: {node.get('category')}\n"
                f"Status: {node.get('status')}\n"
                f"Summary: {str(node.get('summary') or '')[:350]}\n"
                f"Stage A: {stage_a.get('recommendation')} — {stage_a.get('reason')}\n"
                f"Evidence: {'; '.join(prior_evidence[:4])}"
            )
            resp = httpx.post(
                f"{cfg['base_url'].rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {cfg['api_key']}"},
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "You are a cautious knowledge curation auditor. Output strict JSON only."},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 120,
                },
                timeout=12.0,
            )
            if resp.status_code != 200:
                return None
            content = resp.json()["choices"][0]["message"]["content"].strip()
            match = re.search(r"\{[\s\S]*\}", content)
            if not match:
                return None
            parsed = json.loads(match.group(0))
            rec = str(parsed.get("recommendation") or "").upper()
            if rec not in RECOMMENDATIONS:
                return None
            return {
                "model": model,
                "recommendation": rec,
                "reason": str(parsed.get("reason") or "")[:240],
                "independent_corroboration": False,
            }
        except Exception:
            return None

    # ── Curation Run (Dry-Run & Incremental Scheduled / On-Demand) ───────────

    def run_curation_cycle(
        self,
        *,
        mode: str = "on_demand",
        dry_run: bool = True,
        use_stage_b: bool = True,
        use_llm: bool = False,
        limit: int | None = None,
        force_reevaluate: bool = False,
        vector_engine: Any = None,
    ) -> dict[str, Any]:
        """Run incremental or full-inventory curation evaluation.

        NEVER permanently deletes any node. When dry_run=False, populates/updates
        the persistent human review queue for actionable recommendations.
        """
        run_id = f"curate-{uuid.uuid4().hex[:10]}"
        started_at = _now_wib_str()
        now_ts = time.time()
        max_stage_b = 40 if mode == "daily" else (120 if mode == "weekly" else 200)
        max_llm_calls = 8 if use_llm else 0

        conn = self.intel._connect()
        try:
            ctx = self._load_evaluation_context(conn)
            where = ""
            params: list[Any] = []
            if not force_reevaluate and not dry_run:
                # Incremental: only evaluate new/changed nodes or nodes never evaluated
                where = "WHERE (last_evaluated_ts = 0 OR last_evaluated_ts < updated_ts OR status IN ('contested', 'quarantined'))"
            limit_sql = f" LIMIT {int(limit)}" if (limit is not None and int(limit) > 0) else ""
            rows = conn.execute(
                f"SELECT * FROM canonical_nodes {where} ORDER BY updated_ts DESC, id DESC{limit_sql}",
                params,
            ).fetchall()
            nodes = [self.intel._row_to_node(r) for r in rows]
        finally:
            conn.close()

        counts: dict[str, int] = {rec: 0 for rec in RECOMMENDATIONS}
        stage_b_count = 0
        llm_calls = 0
        flagged_items: list[dict[str, Any]] = []
        removal_candidates: list[dict[str, Any]] = []

        updates_for_db: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []

        for node in nodes:
            stage_a = self.evaluate_node_stage_a(node, ctx)
            stage_b: dict[str, Any] = {"stage": "B", "verified": False, "recommendation": stage_a["recommendation"], "evidence": []}

            if use_stage_b and stage_a.get("needs_stage_b") and stage_b_count < max_stage_b:
                allow_llm = use_llm and llm_calls < max_llm_calls
                stage_b = self.evaluate_node_stage_b(
                    node,
                    stage_a,
                    vector_engine=vector_engine,
                    use_llm=allow_llm,
                )
                stage_b_count += 1
                if stage_b.get("llm_used"):
                    llm_calls += 1

            final_rec = str(stage_b.get("recommendation") or stage_a["recommendation"])
            counts[final_rec] = counts.get(final_rec, 0) + 1

            combined_evidence = list(stage_a.get("evidence") or []) + list(stage_b.get("evidence") or [])
            final_reason = stage_a["reason"]
            if stage_b.get("disagreed"):
                final_reason = f"{stage_a['reason']} ({stage_b.get('note')})"

            entry = {
                "node_id": int(node["id"]),
                "title": str(node.get("title") or ""),
                "category": str(node.get("category") or ""),
                "status": str(node.get("status") or ""),
                "recommendation": final_rec,
                "reason": final_reason,
                "evidence": combined_evidence,
                "stage_a": stage_a,
                "stage_b": stage_b,
                "conflicting_node_ids": stage_a.get("conflicting_node_ids") or [],
                "superseding_node_id": stage_a.get("superseding_node_id"),
                "dependencies": stage_a.get("dependencies") or {},
                "estimated_impact": stage_a.get("estimated_impact") or "",
                "content_hash": stage_a.get("content_hash") or "",
                "node_updated_ts": float(node.get("updated_ts") or 0.0),
            }
            if final_rec != "RETAIN":
                flagged_items.append(entry)
            if final_rec == "REMOVE_CANDIDATE":
                removal_candidates.append(entry)
            updates_for_db.append((node, stage_a, entry))

        finished_at = _now_wib_str()
        summary = (
            f"Scanned {len(nodes)} nodes ({mode}, dry_run={dry_run}): "
            f"RETAIN={counts['RETAIN']}, REFRESH={counts['REFRESH']}, VERIFY={counts['VERIFY']}, "
            f"MERGE={counts['MERGE']}, CONSOLIDATE={counts['CONSOLIDATE']}, ARCHIVE={counts['ARCHIVE']}, "
            f"QUARANTINE={counts['QUARANTINE']}, PROTECT={counts['PROTECT']}, REMOVE_CANDIDATE={counts['REMOVE_CANDIDATE']}."
        )

        if not dry_run:
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    for node, _stage_a, entry in updates_for_db:
                        nid = entry["node_id"]
                        rec = entry["recommendation"]
                        conn.execute(
                            """
                            UPDATE canonical_nodes
                            SET content_hash = ?, last_evaluated_ts = ?, last_recommendation = ?
                            WHERE id = ?
                            """,
                            (entry["content_hash"], now_ts, rec, nid),
                        )
                        if rec != "RETAIN":
                            # Upsert into human review queue; never overwrite an already-executed/approved decision
                            # unless the node itself changed since review
                            existing = conn.execute(
                                "SELECT id, decision_status, node_content_hash FROM knowledge_curation_queue WHERE node_id = ?",
                                (nid,),
                            ).fetchone()
                            if existing and str(existing["decision_status"]) in {"rejected", "deferred"} and str(existing["node_content_hash"]) == entry["content_hash"]:
                                continue
                            conn.execute(
                                """
                                INSERT INTO knowledge_curation_queue (
                                    node_id, recommendation, decision_status, stage_a_json, stage_b_json,
                                    reason, evidence_json, conflicting_node_ids_json, superseding_node_id,
                                    dependencies_json, estimated_impact, node_content_hash, node_updated_ts,
                                    evaluated_at, evaluated_ts
                                ) VALUES (?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(node_id) DO UPDATE SET
                                    recommendation = excluded.recommendation,
                                    decision_status = CASE
                                        WHEN knowledge_curation_queue.decision_status IN ('pending', 'stale', 'failed') THEN 'pending'
                                        WHEN knowledge_curation_queue.node_content_hash != excluded.node_content_hash THEN 'pending'
                                        ELSE knowledge_curation_queue.decision_status
                                    END,
                                    stage_a_json = excluded.stage_a_json,
                                    stage_b_json = excluded.stage_b_json,
                                    reason = excluded.reason,
                                    evidence_json = excluded.evidence_json,
                                    conflicting_node_ids_json = excluded.conflicting_node_ids_json,
                                    superseding_node_id = excluded.superseding_node_id,
                                    dependencies_json = excluded.dependencies_json,
                                    estimated_impact = excluded.estimated_impact,
                                    node_content_hash = excluded.node_content_hash,
                                    node_updated_ts = excluded.node_updated_ts,
                                    evaluated_at = excluded.evaluated_at,
                                    evaluated_ts = excluded.evaluated_ts
                                """,
                                (
                                    nid,
                                    rec,
                                    json.dumps(entry["stage_a"]),
                                    json.dumps(entry["stage_b"]),
                                    entry["reason"],
                                    json.dumps(entry["evidence"]),
                                    json.dumps(entry["conflicting_node_ids"]),
                                    entry["superseding_node_id"],
                                    json.dumps(entry["dependencies"]),
                                    entry["estimated_impact"],
                                    entry["content_hash"],
                                    entry["node_updated_ts"],
                                    finished_at,
                                    now_ts,
                                ),
                            )
                    conn.execute(
                        """
                        INSERT INTO knowledge_curation_runs
                            (run_id, mode, started_at, finished_at, nodes_scanned, stage_b_evaluated, llm_calls, counts_json, summary, dry_run)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                        """,
                        (run_id, mode, started_at, finished_at, len(nodes), stage_b_count, llm_calls, json.dumps(counts), summary),
                    )
                    conn.commit()
                finally:
                    conn.close()
        else:
            # Record dry-run metadata only (never mutates canonical_nodes or queue)
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO knowledge_curation_runs
                            (run_id, mode, started_at, finished_at, nodes_scanned, stage_b_evaluated, llm_calls, counts_json, summary, dry_run)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                        """,
                        (run_id, mode, started_at, finished_at, len(nodes), stage_b_count, llm_calls, json.dumps(counts), summary),
                    )
                    conn.commit()
                finally:
                    conn.close()

        return {
            "ok": True,
            "run_id": run_id,
            "mode": mode,
            "dry_run": dry_run,
            "started_at": started_at,
            "finished_at": finished_at,
            "nodes_scanned": len(nodes),
            "stage_b_evaluated": stage_b_count,
            "llm_calls": llm_calls,
            "counts": counts,
            "summary": summary,
            "permanent_deletions_executed": 0,
            "flagged_count": len(flagged_items),
            "removal_candidates_sample": [
                {
                    "node_id": item["node_id"],
                    "title": item["title"],
                    "category": item["category"],
                    "reason": item["reason"],
                    "evidence": item["evidence"],
                    "superseding_node_id": item["superseding_node_id"],
                }
                for item in removal_candidates[:25]
            ],
        }

    # ── Human-in-the-Loop Review Queue ───────────────────────────────────────

    def list_review_queue(
        self,
        *,
        category: str | None = None,
        recommendation: str | None = None,
        decision_status: str | None = "pending",
        freshness: str | None = None,
        reason: str | None = None,
        query: str | None = None,
        sort: str = "priority",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        bounded_limit = max(1, min(int(limit), 100))
        bounded_offset = max(0, int(offset))
        now_dt = _now_wib()
        now_ts = time.time()

        conn = self.intel._connect()
        try:
            # Summary counts across pending items
            pending_by_rec = {
                str(r["recommendation"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT recommendation, COUNT(*) AS cnt FROM knowledge_curation_queue WHERE decision_status = 'pending' GROUP BY recommendation"
                ).fetchall()
            }
            pending_total = sum(pending_by_rec.values())

            clauses: list[str] = []
            params: list[Any] = []
            if decision_status and decision_status != "all":
                clauses.append("q.decision_status = ?")
                params.append(decision_status)
            if recommendation and recommendation != "all":
                clauses.append("q.recommendation = ?")
                params.append(recommendation.upper())
            if category and category != "all":
                clauses.append("cn.category = ?")
                params.append(category)
            if reason:
                clauses.append("LOWER(q.reason) LIKE ?")
                params.append(f"%{reason.strip().lower()[:120]}%")
            if query:
                like = f"%{query.strip().lower()[:160]}%"
                clauses.append("(LOWER(COALESCE(cn.title, '')) LIKE ? OR LOWER(COALESCE(cn.summary, '')) LIKE ? OR LOWER(q.reason) LIKE ?)")
                params.extend((like, like, like))

            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""
                SELECT q.*,
                       cn.topic_key, cn.category, cn.title, cn.summary, cn.sources_json,
                       cn.status AS node_status, cn.confidence, cn.corroboration_count,
                       cn.first_seen, cn.last_updated, cn.ttl_expires_at, cn.created_ts,
                       cn.updated_ts, cn.is_pinned, cn.is_protected, cn.protection_reason,
                       cn.lifecycle_class
                FROM knowledge_curation_queue q
                LEFT JOIN canonical_nodes cn ON cn.id = q.node_id
                {where}
                ORDER BY q.evaluated_ts DESC, q.id DESC
                """,
                params,
            ).fetchall()

            # Load usage history for displayed nodes
            node_ids = [int(r["node_id"]) for r in rows]
            usage_map: dict[int, dict[str, int]] = {}
            if node_ids:
                placeholders = ",".join("?" for _ in node_ids)
                for ur in conn.execute(
                    f"SELECT node_id, event_type, COUNT(*) AS cnt FROM knowledge_usage_events WHERE node_id IN ({placeholders}) GROUP BY node_id, event_type",
                    node_ids,
                ).fetchall():
                    usage_map.setdefault(int(ur["node_id"]), {})[str(ur["event_type"])] = int(ur["cnt"])

            # Load superseding node titles
            sup_ids = list({int(r["superseding_node_id"]) for r in rows if r["superseding_node_id"] is not None})
            sup_map: dict[int, dict[str, Any]] = {}
            if sup_ids:
                placeholders = ",".join("?" for _ in sup_ids)
                for sr in conn.execute(
                    f"SELECT id, title, category, status, corroboration_count FROM canonical_nodes WHERE id IN ({placeholders})",
                    sup_ids,
                ).fetchall():
                    sup_map[int(sr["id"])] = dict(sr)

            enriched: list[dict[str, Any]] = []
            for r in rows:
                nid = int(r["node_id"])
                ttl_dt = parse_wib_timestamp(r["ttl_expires_at"])
                is_expired = ttl_dt is not None and ttl_dt < now_dt
                freshness_label = "expired" if is_expired else ("fresh" if ttl_dt else "no_ttl")
                if freshness and freshness != "all" and freshness_label != freshness:
                    continue
                created_ts = float(r["created_ts"] or now_ts)
                age_days = round(max(0.0, (now_ts - created_ts) / 86400.0), 1)
                try:
                    sources = json.loads(r["sources_json"] or "[]")
                except Exception:
                    sources = []
                try:
                    evidence = json.loads(r["evidence_json"] or "[]")
                except Exception:
                    evidence = []
                try:
                    stage_a = json.loads(r["stage_a_json"] or "{}")
                except Exception:
                    stage_a = {}
                try:
                    stage_b = json.loads(r["stage_b_json"] or "{}")
                except Exception:
                    stage_b = {}
                try:
                    conflicting_ids = json.loads(r["conflicting_node_ids_json"] or "[]")
                except Exception:
                    conflicting_ids = []
                try:
                    dependencies = json.loads(r["dependencies_json"] or "{}")
                except Exception:
                    dependencies = {}

                sup_id = r["superseding_node_id"]
                enriched.append(
                    {
                        "queue_id": int(r["id"]),
                        "node_id": nid,
                        "node_exists": r["title"] is not None,
                        "title": str(r["title"] or f"[Removed node #{nid}]"),
                        "content_preview": str(r["summary"] or "")[:320],
                        "category": str(r["category"] or ""),
                        "node_status": str(r["node_status"] or "removed"),
                        "sources": sources[:5],
                        "age_days": age_days,
                        "first_seen": r["first_seen"],
                        "last_updated": r["last_updated"],
                        "ttl_expires_at": r["ttl_expires_at"],
                        "freshness": freshness_label,
                        "is_pinned": bool(r["is_pinned"]),
                        "is_protected": bool(r["is_protected"]),
                        "lifecycle_class": str(r["lifecycle_class"] or "unclassified"),
                        "usage_history": usage_map.get(nid, {}),
                        "recommendation": str(r["recommendation"]),
                        "decision_status": str(r["decision_status"]),
                        "reason": str(r["reason"] or ""),
                        "evidence": evidence,
                        "stage_a": stage_a,
                        "stage_b": stage_b,
                        "conflicting_node_ids": conflicting_ids,
                        "superseding_node_id": sup_id,
                        "superseding_node": sup_map.get(int(sup_id)) if sup_id is not None else None,
                        "dependencies": dependencies,
                        "estimated_impact": str(r["estimated_impact"] or ""),
                        "evaluated_at": r["evaluated_at"],
                        "reviewed_at": r["reviewed_at"],
                        "reviewed_by": r["reviewed_by"],
                        "review_note": r["review_note"],
                        "override_action": r["override_action"],
                        "is_irreversible": str(r["recommendation"]) == "REMOVE_CANDIDATE",
                    }
                )

            if sort == "priority":
                enriched.sort(
                    key=lambda x: (
                        _PRIORITY_RANK.get(x["recommendation"], 99),
                        -x["age_days"],
                        x["node_id"],
                    )
                )
            elif sort == "oldest":
                enriched.sort(key=lambda x: (-x["age_days"], x["node_id"]))
            elif sort == "newest":
                enriched.sort(key=lambda x: (x["age_days"], -x["node_id"]))
            elif sort == "category":
                enriched.sort(key=lambda x: (x["category"], _PRIORITY_RANK.get(x["recommendation"], 99)))

            total_matching = len(enriched)
            page = enriched[bounded_offset : bounded_offset + bounded_limit]

            return {
                "pending_total": pending_total,
                "pending_by_recommendation": pending_by_rec,
                "total": total_matching,
                "limit": bounded_limit,
                "offset": bounded_offset,
                "items": page,
                "checked_at": _now_wib_str(),
            }
        finally:
            conn.close()

    def _log_audit(
        self,
        conn: sqlite3.Connection,
        *,
        action: str,
        node_id: int | None,
        actor: str,
        details: dict[str, Any],
    ) -> None:
        conn.execute(
            """
            INSERT INTO knowledge_audit_log (action, node_id, actor, details_json, created_at, created_ts)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (action, node_id, actor, json.dumps(details), _now_wib_str(), time.time()),
        )

    def decide_queue_item(
        self,
        queue_id: int,
        *,
        decision: str,
        actor: str = "owner",
        override_action: str | None = None,
        note: str = "",
        confirm_permanent_removal: bool = False,
        vector_engine: Any = None,
        learning_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        """Process a human review decision on one queue item."""
        decision_norm = decision.strip().lower()
        if decision_norm not in {"approve", "reject", "defer", "change_action", "request_verification"}:
            raise ValueError(f"Unsupported decision: {decision}")

        conn = self.intel._connect()
        try:
            row = conn.execute(
                "SELECT * FROM knowledge_curation_queue WHERE id = ?",
                (int(queue_id),),
            ).fetchone()
            if not row:
                raise LookupError("Review queue item not found")
            q_item = dict(row)
        finally:
            conn.close()

        node_id = int(q_item["node_id"])
        rec = str(q_item["recommendation"])
        now_str = _now_wib_str()

        if decision_norm == "defer":
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    conn.execute(
                        "UPDATE knowledge_curation_queue SET decision_status = 'deferred', reviewed_at = ?, reviewed_by = ?, review_note = ? WHERE id = ?",
                        (now_str, actor, note[:300], int(queue_id)),
                    )
                    self._log_audit(conn, action="queue_deferred", node_id=node_id, actor=actor, details={"queue_id": queue_id, "note": note[:200]})
                    conn.commit()
                finally:
                    conn.close()
            return {"ok": True, "queue_id": queue_id, "node_id": node_id, "decision_status": "deferred"}

        if decision_norm == "reject":
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    conn.execute(
                        "UPDATE knowledge_curation_queue SET decision_status = 'rejected', reviewed_at = ?, reviewed_by = ?, review_note = ? WHERE id = ?",
                        (now_str, actor, note[:300], int(queue_id)),
                    )
                    self._log_audit(conn, action="queue_rejected", node_id=node_id, actor=actor, details={"queue_id": queue_id, "recommendation": rec, "note": note[:200]})
                    conn.commit()
                finally:
                    conn.close()
            return {"ok": True, "queue_id": queue_id, "node_id": node_id, "decision_status": "rejected", "retained": True}

        if decision_norm == "request_verification":
            node = self.intel.get_node(node_id, include_archived=True)
            if node is None:
                raise LookupError("Canonical node not found")
            try:
                stage_a = json.loads(q_item["stage_a_json"] or "{}")
            except Exception:
                stage_a = {}
            stage_b = self.evaluate_node_stage_b(node, stage_a, vector_engine=vector_engine, use_llm=True)
            new_rec = str(stage_b.get("recommendation") or rec)
            evidence = list(stage_a.get("evidence") or []) + list(stage_b.get("evidence") or [])
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    conn.execute(
                        """
                        UPDATE knowledge_curation_queue
                        SET recommendation = ?, stage_b_json = ?, evidence_json = ?,
                            decision_status = 'pending', evaluated_at = ?, evaluated_ts = ?, review_note = ?
                        WHERE id = ?
                        """,
                        (new_rec, json.dumps(stage_b), json.dumps(evidence), now_str, time.time(), note[:300], int(queue_id)),
                    )
                    self._log_audit(conn, action="verification_requested", node_id=node_id, actor=actor, details={"queue_id": queue_id, "new_recommendation": new_rec})
                    conn.commit()
                finally:
                    conn.close()
            return {"ok": True, "queue_id": queue_id, "node_id": node_id, "recommendation": new_rec, "stage_b": stage_b}

        # Determine effective action (approve uses current recommendation; change_action uses override_action)
        action_to_run = (override_action or rec).strip().upper() if decision_norm == "change_action" else rec
        if action_to_run not in RECOMMENDATIONS:
            raise ValueError(f"Invalid action: {action_to_run}")

        # Execute the approved/overridden action
        exec_result: dict[str, Any] = {}
        final_status = "executed"

        if action_to_run == "REMOVE_CANDIDATE":
            if not confirm_permanent_removal:
                raise ValueError(
                    "Permanent removal requires explicit confirmation (confirm_permanent_removal=true)."
                )
            removal = self.execute_permanent_removal(
                node_id,
                actor=actor,
                reason=note or str(q_item.get("reason") or "Approved removal candidate"),
                expected_content_hash=str(q_item.get("node_content_hash") or ""),
                expected_updated_ts=float(q_item.get("node_updated_ts") or 0.0),
                vector_engine=vector_engine,
                learning_engine=learning_engine,
                store=store,
            )
            if not removal.get("ok"):
                if removal.get("stale_approval"):
                    final_status = "stale"
                else:
                    final_status = "failed"
            exec_result = removal
        elif action_to_run == "ARCHIVE":
            updated = self.intel.archive_node(node_id)
            if updated is None:
                raise LookupError("Canonical node not found")
            if vector_engine is not None:
                try:
                    vector_engine.delete_document(f"intel_node:{node_id}")
                except Exception:
                    pass
            exec_result = {"ok": True, "action": "archived", "reversible": True, "node_id": node_id}
        elif action_to_run == "PROTECT":
            updated = self.intel.set_node_protection(node_id, True, note or "Protected via Knowledge Review")
            if updated is None:
                raise LookupError("Canonical node not found")
            exec_result = {"ok": True, "action": "protected", "node_id": node_id}
        elif action_to_run == "QUARANTINE":
            updated = self.intel.quarantine_node(node_id, reason=note or str(q_item.get("reason") or ""))
            if updated is None:
                raise LookupError("Canonical node not found")
            if vector_engine is not None:
                try:
                    vector_engine.delete_document(f"intel_node:{node_id}")
                except Exception:
                    pass
            exec_result = {"ok": True, "action": "quarantined", "node_id": node_id}
        elif action_to_run == "RETAIN":
            updated = self.intel.get_node(node_id, include_archived=True)
            if updated and updated.get("status") == "archived":
                self.intel.restore_archived_node(node_id)
            exec_result = {"ok": True, "action": "retained", "node_id": node_id}
        elif action_to_run == "MERGE":
            sup_id = q_item.get("superseding_node_id")
            if sup_id is None:
                raise ValueError("Cannot execute MERGE without a superseding_node_id")
            exec_result = self._execute_merge(node_id, int(sup_id), vector_engine=vector_engine)
        else:
            # REFRESH / VERIFY / CONSOLIDATE -> record human approval & keep node intact
            exec_result = {"ok": True, "action": action_to_run.lower(), "node_id": node_id, "reversible": True}

        with self.intel._file_lock():
            conn = self.intel._connect()
            try:
                conn.execute(
                    """
                    UPDATE knowledge_curation_queue
                    SET decision_status = ?, reviewed_at = ?, reviewed_by = ?,
                        review_note = ?, override_action = ?, execution_result_json = ?
                    WHERE id = ?
                    """,
                    (
                        final_status,
                        now_str,
                        actor,
                        note[:300],
                        action_to_run if decision_norm == "change_action" else None,
                        json.dumps(exec_result),
                        int(queue_id),
                    ),
                )
                self._log_audit(
                    conn,
                    action=f"queue_{decision_norm}_{action_to_run.lower()}",
                    node_id=node_id,
                    actor=actor,
                    details={"queue_id": queue_id, "status": final_status, "result": exec_result},
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": bool(exec_result.get("ok", True)),
            "queue_id": queue_id,
            "node_id": node_id,
            "action": action_to_run,
            "decision_status": final_status,
            "result": exec_result,
        }

    def _execute_merge(
        self,
        source_node_id: int,
        target_node_id: int,
        *,
        vector_engine: Any = None,
    ) -> dict[str, Any]:
        """Merge source provenance and unique key facts into target, then reversibly archive source."""
        src = self.intel.get_node(source_node_id, include_archived=False)
        tgt = self.intel.get_node(target_node_id, include_archived=False)
        if not src or not tgt:
            raise LookupError("Source or target canonical node not found for merge")
        merged_sources = list(tgt.get("sources") or [])
        seen_urls = {str(s.get("url") or "") for s in merged_sources if isinstance(s, dict)}
        for s in src.get("sources") or []:
            url = str(s.get("url") or "") if isinstance(s, dict) else ""
            if url and url not in seen_urls:
                merged_sources.append(s)
                seen_urls.add(url)

        merged_facts = list(tgt.get("key_facts") or [])
        seen_facts = {
            str(f.get("fact") if isinstance(f, dict) else f).strip().lower() for f in merged_facts
        }
        for f in src.get("key_facts") or []:
            ft = str(f.get("fact") if isinstance(f, dict) else f).strip().lower()
            if ft and ft not in seen_facts:
                merged_facts.append(f)
                seen_facts.add(ft)

        now_str = _now_wib_str()
        now_ts = time.time()
        with self.intel._file_lock():
            conn = self.intel._connect()
            try:
                conn.execute(
                    """
                    UPDATE canonical_nodes
                    SET sources_json = ?, key_facts_json = ?,
                        corroboration_count = MAX(corroboration_count, ?),
                        last_updated = ?, updated_ts = ?
                    WHERE id = ?
                    """,
                    (
                        json.dumps(merged_sources),
                        json.dumps(merged_facts),
                        len(merged_sources),
                        now_str,
                        now_ts,
                        target_node_id,
                    ),
                )
                conn.execute(
                    "UPDATE canonical_nodes SET superseded_by = ?, updated_ts = ? WHERE id = ?",
                    (target_node_id, now_ts, source_node_id),
                )
                conn.commit()
            finally:
                conn.close()
        self.intel.archive_node(source_node_id)
        if vector_engine is not None:
            try:
                vector_engine.delete_document(f"intel_node:{source_node_id}")
            except Exception:
                pass
        return {
            "ok": True,
            "action": "merged",
            "source_node_id": source_node_id,
            "target_node_id": target_node_id,
            "sources_after": len(merged_sources),
            "key_facts_after": len(merged_facts),
            "reversible": True,
        }

    def bulk_decide_queue(
        self,
        *,
        queue_ids: list[int] | None = None,
        approve_all_reviewed: bool = False,
        decision: str = "approve",
        override_action: str | None = None,
        note: str = "",
        confirm_permanent_removal: bool = False,
        actor: str = "owner",
        vector_engine: Any = None,
        learning_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        target_ids: list[int] = list(dict.fromkeys(int(i) for i in (queue_ids or []) if int(i) > 0))
        if approve_all_reviewed and not target_ids:
            conn = self.intel._connect()
            try:
                rows = conn.execute(
                    "SELECT id FROM knowledge_curation_queue WHERE decision_status = 'pending' ORDER BY id ASC LIMIT 200"
                ).fetchall()
                target_ids = [int(r["id"]) for r in rows]
            finally:
                conn.close()

        results: list[dict[str, Any]] = []
        succeeded = 0
        failed = 0
        for qid in target_ids:
            try:
                res = self.decide_queue_item(
                    qid,
                    decision=decision,
                    actor=actor,
                    override_action=override_action,
                    note=note,
                    confirm_permanent_removal=confirm_permanent_removal,
                    vector_engine=vector_engine,
                    learning_engine=learning_engine,
                    store=store,
                )
                results.append(res)
                if res.get("ok"):
                    succeeded += 1
                else:
                    failed += 1
            except Exception as exc:
                failed += 1
                results.append({"ok": False, "queue_id": qid, "error": str(exc)})

        return {
            "ok": failed == 0,
            "processed": len(target_ids),
            "succeeded": succeeded,
            "failed": failed,
            "results": results,
        }

    # ── Safe Coordinated Permanent Removal ───────────────────────────────────

    def execute_permanent_removal(
        self,
        node_id: int,
        *,
        actor: str = "owner",
        reason: str = "",
        expected_content_hash: str | None = None,
        expected_updated_ts: float | None = None,
        vector_engine: Any = None,
        learning_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        """Execute coordinated permanent removal across all active stores with revalidation & tombstones."""
        now_str = _now_wib_str()
        now_ts = time.time()

        # 1. Pre-deletion revalidation (prevents stale approvals or deleting protected knowledge)
        with self.intel._file_lock():
            conn = self.intel._connect()
            try:
                row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (int(node_id),)).fetchone()
                if not row:
                    return {"ok": False, "error": "Canonical node not found", "node_id": node_id}
                node = self.intel._row_to_node(row)

                pol_row = conn.execute(
                    "SELECT protected FROM intel_retention_policies WHERE category = ?",
                    (node["category"],),
                ).fetchone()
                cat_protected = bool(pol_row["protected"]) if pol_row else False

                if node["is_pinned"] or node["is_protected"] or cat_protected:
                    self._log_audit(
                        conn,
                        action="permanent_removal_blocked_protected",
                        node_id=node_id,
                        actor=actor,
                        details={"pinned": node["is_pinned"], "protected": node["is_protected"], "category_protected": cat_protected},
                    )
                    conn.commit()
                    return {
                        "ok": False,
                        "blocked_protected": True,
                        "error": "Removal aborted: node or category is protected/pinned.",
                        "node_id": node_id,
                    }

                current_hash = str(row["content_hash"] or "") or compute_node_content_hash(
                    node["title"], node["summary"], node["key_facts"]
                )
                current_updated = float(row["updated_ts"] or 0.0)
                if expected_content_hash and expected_content_hash != current_hash:
                    self._log_audit(
                        conn,
                        action="permanent_removal_blocked_stale",
                        node_id=node_id,
                        actor=actor,
                        details={"expected_hash": expected_content_hash, "current_hash": current_hash},
                    )
                    conn.commit()
                    return {
                        "ok": False,
                        "stale_approval": True,
                        "error": "Removal aborted: node content changed after review (stale approval).",
                        "node_id": node_id,
                    }
                if expected_updated_ts and abs(current_updated - float(expected_updated_ts)) > 1.0:
                    self._log_audit(
                        conn,
                        action="permanent_removal_blocked_stale",
                        node_id=node_id,
                        actor=actor,
                        details={"expected_updated_ts": expected_updated_ts, "current_updated_ts": current_updated},
                    )
                    conn.commit()
                    return {
                        "ok": False,
                        "stale_approval": True,
                        "error": "Removal aborted: node was updated after review (stale approval).",
                        "node_id": node_id,
                    }

                # Prepare minimal hash-only tombstone fingerprints (NEVER store deleted content)
                tk_hash = hash_fingerprint(node["topic_key"])
                t_hash = hash_fingerprint(node["title"])
                url_hashes = [
                    hash_fingerprint(str(s.get("url") or ""))
                    for s in (node.get("sources") or [])
                    if isinstance(s, dict) and s.get("url")
                ]

                storage_results: dict[str, Any] = {}

                # 2. Authoritative SQLite + FTS5 + usage events + seen_articles reference cleanup
                conn.execute("DELETE FROM canonical_nodes_fts WHERE rowid = ?", (int(node_id),))
                conn.execute("DELETE FROM knowledge_usage_events WHERE node_id = ?", (int(node_id),))
                conn.execute("DELETE FROM canonical_nodes WHERE id = ?", (int(node_id),))

                # Scrub deleted node_id from seen_articles.canonical_node_ids_json
                art_rows = conn.execute(
                    "SELECT url_hash, canonical_node_ids_json FROM seen_articles WHERE canonical_node_ids_json LIKE ?",
                    (f"%{int(node_id)}%",),
                ).fetchall()
                scrubbed_articles = 0
                for ar in art_rows:
                    try:
                        ids = json.loads(ar["canonical_node_ids_json"] or "[]")
                    except Exception:
                        continue
                    if int(node_id) in ids:
                        new_ids = [i for i in ids if i != int(node_id)]
                        conn.execute(
                            "UPDATE seen_articles SET canonical_node_ids_json = ? WHERE url_hash = ?",
                            (json.dumps(new_ids), ar["url_hash"]),
                        )
                        scrubbed_articles += 1

                storage_results["sqlite_canonical_and_fts"] = {"ok": True, "scrubbed_articles": scrubbed_articles}

                # Insert tombstone immediately inside the same SQLite transaction
                cur = conn.execute(
                    """
                    INSERT INTO knowledge_tombstones (
                        original_node_id, topic_key_hash, title_hash, content_hash,
                        url_hashes_json, category, reason, approved_by,
                        removed_at, removed_ts, reconciliation_status, storage_results_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_retry', '{}')
                    """,
                    (
                        int(node_id),
                        tk_hash,
                        t_hash,
                        current_hash,
                        json.dumps(url_hashes),
                        node["category"],
                        reason[:240],
                        actor,
                        now_str,
                        now_ts,
                    ),
                )
                tombstone_id = int(cur.lastrowid)
                conn.commit()
            finally:
                conn.close()

        # 3. Coordinated secondary store removals (outside intel_brain.db lock to prevent deadlocks)
        partial_failure = False

        # 3a. Qdrant + vector_sync.db
        if vector_engine is not None:
            try:
                vector_engine.delete_document(f"intel_node:{int(node_id)}")
                storage_results["vector_qdrant_and_ledger"] = {"ok": True}
            except Exception as exc:
                partial_failure = True
                storage_results["vector_qdrant_and_ledger"] = {"ok": False, "error": str(exc)[:200]}
        else:
            storage_results["vector_qdrant_and_ledger"] = {"ok": True, "skipped": "no_vector_engine"}

        # 3b. Derived learning_engine records referencing this intel_node
        if learning_engine is not None:
            try:
                lconn = learning_engine._connect()
                try:
                    ref_pat = f"%intel_node:{int(node_id)}%"
                    c1 = lconn.execute("DELETE FROM learned_candidates WHERE source_ref LIKE ?", (ref_pat,)).rowcount
                    c2 = lconn.execute("DELETE FROM knowledge_gaps WHERE source_ref LIKE ?", (ref_pat,)).rowcount
                    lconn.commit()
                finally:
                    lconn.close()
                storage_results["learning_derived"] = {"ok": True, "removed_candidates": c1, "removed_gaps": c2}
            except Exception as exc:
                partial_failure = True
                storage_results["learning_derived"] = {"ok": False, "error": str(exc)[:200]}
        else:
            storage_results["learning_derived"] = {"ok": True, "skipped": "no_learning_engine"}

        # 3c. Graph overlay edges specifically referencing this topic_key
        if store is not None and hasattr(store, "remove_overlay_by_cause"):
            try:
                removed_edges = store.remove_overlay_by_cause(node["topic_key"])
                storage_results["graph_overlays"] = {"ok": True, "removed_edges": removed_edges}
            except Exception as exc:
                partial_failure = True
                storage_results["graph_overlays"] = {"ok": False, "error": str(exc)[:200]}
        else:
            storage_results["graph_overlays"] = {"ok": True, "skipped": "no_matching_overlay_hook"}

        reconciliation_status = "partial" if partial_failure else "complete"

        with self.intel._file_lock():
            conn = self.intel._connect()
            try:
                conn.execute(
                    "UPDATE knowledge_tombstones SET reconciliation_status = ?, storage_results_json = ? WHERE id = ?",
                    (reconciliation_status, json.dumps(storage_results), tombstone_id),
                )
                self._log_audit(
                    conn,
                    action="permanent_removal_executed",
                    node_id=node_id,
                    actor=actor,
                    details={
                        "tombstone_id": tombstone_id,
                        "reconciliation_status": reconciliation_status,
                        "storage_results": storage_results,
                    },
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": not partial_failure,
            "node_id": node_id,
            "tombstone_id": tombstone_id,
            "active_storage_removed": True,
            "reconciliation_status": reconciliation_status,
            "storage_results": storage_results,
            "historical_backups_note": "Existing backup snapshots and historical logs are not retroactively rewritten.",
        }

    def reconcile_tombstones(
        self,
        *,
        vector_engine: Any = None,
        learning_engine: Any = None,
    ) -> dict[str, Any]:
        """Idempotently retry secondary-store cleanup for any partially reconciled tombstones."""
        conn = self.intel._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM knowledge_tombstones WHERE reconciliation_status != 'complete' ORDER BY id ASC LIMIT 100"
            ).fetchall()
            pending = [dict(r) for r in rows]
        finally:
            conn.close()

        reconciled = 0
        still_partial = 0
        for t in pending:
            nid = int(t["original_node_id"])
            try:
                res = json.loads(t["storage_results_json"] or "{}")
            except Exception:
                res = {}
            partial = False

            if vector_engine is not None and not res.get("vector_qdrant_and_ledger", {}).get("ok", False):
                try:
                    vector_engine.delete_document(f"intel_node:{nid}")
                    res["vector_qdrant_and_ledger"] = {"ok": True, "retried_at": _now_wib_str()}
                except Exception as exc:
                    partial = True
                    res["vector_qdrant_and_ledger"] = {"ok": False, "error": str(exc)[:200]}

            if learning_engine is not None and not res.get("learning_derived", {}).get("ok", False):
                try:
                    lconn = learning_engine._connect()
                    try:
                        ref_pat = f"%intel_node:{nid}%"
                        c1 = lconn.execute("DELETE FROM learned_candidates WHERE source_ref LIKE ?", (ref_pat,)).rowcount
                        c2 = lconn.execute("DELETE FROM knowledge_gaps WHERE source_ref LIKE ?", (ref_pat,)).rowcount
                        lconn.commit()
                    finally:
                        lconn.close()
                    res["learning_derived"] = {"ok": True, "removed_candidates": c1, "removed_gaps": c2}
                except Exception as exc:
                    partial = True
                    res["learning_derived"] = {"ok": False, "error": str(exc)[:200]}

            new_status = "partial" if partial else "complete"
            if new_status == "complete":
                reconciled += 1
            else:
                still_partial += 1
            with self.intel._file_lock():
                conn = self.intel._connect()
                try:
                    conn.execute(
                        "UPDATE knowledge_tombstones SET reconciliation_status = ?, storage_results_json = ? WHERE id = ?",
                        (new_status, json.dumps(res), int(t["id"])),
                    )
                    conn.commit()
                finally:
                    conn.close()

        return {
            "ok": still_partial == 0,
            "checked": len(pending),
            "reconciled": reconciled,
            "still_partial": still_partial,
            "checked_at": _now_wib_str(),
        }

    def get_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        conn = self.intel._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM knowledge_curation_runs ORDER BY started_at DESC LIMIT ?",
                (max(1, min(int(limit), 100)),),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["counts"] = json.loads(d.pop("counts_json", "{}") or "{}")
                except Exception:
                    d["counts"] = {}
                d["dry_run"] = bool(d.get("dry_run"))
                out.append(d)
            return out
        finally:
            conn.close()

    def get_audit_history(self, *, limit: int = 50) -> dict[str, Any]:
        conn = self.intel._connect()
        try:
            audit_rows = conn.execute(
                "SELECT * FROM knowledge_audit_log ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            tomb_rows = conn.execute(
                "SELECT id, original_node_id, category, reason, approved_by, removed_at, reconciliation_status, storage_results_json FROM knowledge_tombstones ORDER BY id DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
            audits = []
            for r in audit_rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
                except Exception:
                    d["details"] = {}
                audits.append(d)
            tombstones = []
            for r in tomb_rows:
                d = dict(r)
                try:
                    d["storage_results"] = json.loads(d.pop("storage_results_json", "{}") or "{}")
                except Exception:
                    d["storage_results"] = {}
                tombstones.append(d)
            return {"audit_log": audits, "tombstones": tombstones, "checked_at": _now_wib_str()}
        finally:
            conn.close()
