"""Comprehensive tests for Automated Knowledge Curation, Hybrid Verification & Human-Approved Removal."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from friday_api import create_app
from friday_chat import record_answer_knowledge_telemetry
from intel_engine import IntelEngine
from learning_engine import SelfLearningEngine


class _FakeVectorEngine:
    def __init__(self, *, fail_delete: bool = False) -> None:
        self.fail_delete = fail_delete
        self.deleted_keys: list[str] = []

    def delete_document(self, doc_key: str) -> None:
        if self.fail_delete:
            raise RuntimeError("Qdrant temporarily unavailable")
        self.deleted_keys.append(doc_key)

    def get_status(self) -> dict[str, Any]:
        return {"qdrant_reachable": True, "qdrant_points": 10, "indexed_by_kind": {"intel_node": 5}}

    def search(self, query: str, limit: int = 4, kinds: list[str] | None = None) -> list[dict[str, Any]]:
        return []


def _seed_node(
    engine: IntelEngine,
    *,
    topic_key: str,
    category: str = "dev_tools",
    title: str,
    summary: str,
    url: str = "https://example.test/article",
    trust_score: float = 0.85,
    key_facts: list[dict[str, Any]] | None = None,
    ttl_days: int = 21,
) -> dict[str, Any]:
    _, node = engine.upsert_canonical_node(
        topic_key=topic_key,
        category=category,
        title=title,
        summary=summary,
        key_facts=key_facts if key_facts is not None else [{"date": "2026-12-01", "fact": f"Fact for {topic_key}"}],
        source={"url": url, "domain": "example.test", "trust_score": trust_score},
        ttl_days=ttl_days,
    )
    return node


def test_stage_a_guardrails_zero_usage_expired_ttl_unverified_and_protected(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)

    # 1. Zero-usage fresh unverified candidate -> MUST NOT be REMOVE_CANDIDATE
    unused = _seed_node(
        engine,
        topic_key="rust-async-guide",
        category="dev_tools",
        title="Rust async runtime internals",
        summary="Detailed guide on Tokio work-stealing scheduler and task polling performance.",
        trust_score=0.80,
    )
    # 2. Expired durable node -> MUST NOT be REMOVE_CANDIDATE (should be REFRESH)
    expired_durable = _seed_node(
        engine,
        topic_key="linux-kernel-ebpf",
        category="infra_security",
        title="Linux eBPF verifier architecture",
        summary="Technical architecture of Linux kernel eBPF bytecode verification and JIT.",
        url="https://kernel.example.test/ebpf",
        ttl_days=0,
    )
    # 3. Expired temporary intel -> ARCHIVE (reversible), not REMOVE_CANDIDATE
    expired_temp = _seed_node(
        engine,
        topic_key="btc-spot-price-dip",
        category="crypto",
        title="Bitcoin intraday move on Tuesday",
        summary="Short-lived intraday spot market swing across Asian exchanges.",
        url="https://markets.example.test/btc",
        ttl_days=0,
    )
    # 4. Protected node -> ALWAYS PROTECT
    protected = _seed_node(
        engine,
        topic_key="personal-study-notes",
        category="campus",
        title="UNDIRA Distributed Systems Exam Outline",
        summary="Core Raft consensus and vector clock study guide for final exam.",
        url="https://campus.example.test/raft",
    )
    engine.set_node_protection(protected["id"], True, "Core exam reference")

    conn = engine._connect()
    try:
        conn.execute(
            "UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id IN (?, ?)",
            (expired_durable["id"], expired_temp["id"]),
        )
        conn.commit()
    finally:
        conn.close()

    run = engine.curation.run_curation_cycle(mode="on_demand", dry_run=True, use_stage_b=True, use_llm=False)
    assert run["ok"] is True
    assert run["dry_run"] is True
    assert run["permanent_deletions_executed"] == 0
    assert run["counts"]["REMOVE_CANDIDATE"] == 0
    assert run["counts"]["PROTECT"] >= 1
    assert run["counts"]["REFRESH"] >= 1
    assert run["counts"]["ARCHIVE"] >= 1
    assert run["counts"]["RETAIN"] >= 1

    # Verify specific per-node Stage A outcomes
    conn = engine._connect()
    try:
        ctx = engine.curation._load_evaluation_context(conn)
    finally:
        conn.close()
    assert engine.curation.evaluate_node_stage_a(engine.get_node(unused["id"]), ctx)["recommendation"] == "RETAIN"
    assert engine.curation.evaluate_node_stage_a(engine.get_node(expired_durable["id"]), ctx)["recommendation"] == "REFRESH"
    assert engine.curation.evaluate_node_stage_a(engine.get_node(expired_temp["id"]), ctx)["recommendation"] == "ARCHIVE"
    assert engine.curation.evaluate_node_stage_a(engine.get_node(protected["id"]), ctx)["recommendation"] == "PROTECT"


def test_stage_b_disagreement_downgrades_removal_when_unique_facts_exist(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    strong = _seed_node(
        engine,
        topic_key="postgres-btree-vacuum",
        category="dev_tools",
        title="Postgres B-Tree vacuum tuning guide",
        summary="How to tune autovacuum scale factor and fillfactor parameters for Postgres tables.",
        url="https://postgres.example.test/vacuum",
        trust_score=0.95,
        key_facts=[{"date": "2026-12-01", "fact": "Default autovacuum_vacuum_scale_factor is 0.2."}],
    )
    # Manually insert a duplicate row with same content_hash but an extra unique source URL
    conn = engine._connect()
    try:
        strong_row = conn.execute("SELECT * FROM canonical_nodes WHERE id = ?", (strong["id"],)).fetchone()
        conn.execute(
            """
            INSERT INTO canonical_nodes (
                topic_key, category, title, summary, key_facts_json, metrics_json,
                sources_json, related_entities_json, personal_relevance, status,
                confidence, corroboration_count, batch_id, first_seen, last_updated,
                ttl_expires_at, created_ts, updated_ts, content_hash
            ) VALUES (?, ?, ?, ?, ?, '{}', ?, '[]', '', 'candidate', 0.70, 1, 'dup', ?, ?, ?, ?, ?, ?)
            """,
            (
                "ai_ml:qdrant-hnsw-dup",
                "ai_ml",
                strong_row["title"],
                strong_row["summary"],
                strong_row["key_facts_json"],
                json.dumps([{"url": "https://independent-bench.example.test/hnsw", "domain": "independent-bench.example.test", "trust_score": 0.85}]),
                strong_row["first_seen"],
                strong_row["last_updated"],
                strong_row["ttl_expires_at"],
                strong_row["created_ts"],
                strong_row["updated_ts"] - 10,
                strong_row["content_hash"],
            ),
        )
        dup_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.commit()
        ctx = engine.curation._load_evaluation_context(conn)
    finally:
        conn.close()

    dup_node = engine.get_node(dup_id)
    stage_a = engine.curation.evaluate_node_stage_a(dup_node, ctx)
    assert stage_a["recommendation"] == "REMOVE_CANDIDATE"

    stage_b = engine.curation.evaluate_node_stage_b(dup_node, stage_a)
    assert stage_b["disagreed"] is True
    assert stage_b["recommendation"] == "MERGE"


def test_human_approval_permanent_removal_tombstone_and_reingestion_block(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    learner = SelfLearningEngine(tmp_path)
    fake_vec = _FakeVectorEngine(fail_delete=False)

    # Seed a broken stub with no valid URL, minimal summary, no facts -> REMOVE_CANDIDATE
    stub = _seed_node(
        engine,
        topic_key="broken-stub-entry",
        category="gaming",
        title="Broken stub",
        summary="Short broken stub.",
        url="",
        key_facts=[],
    )
    # Seed an unrelated node to ensure it is NEVER touched
    unrelated = _seed_node(
        engine,
        topic_key="unrelated-valid-node",
        category="dev_tools",
        title="Valid unrelated record",
        summary="Completely unrelated technical documentation that must remain untouched.",
        url="https://docs.example.test/valid",
    )

    # Add a derived learning candidate referencing the stub
    lconn = learner._connect()
    try:
        lconn.execute(
            """
            INSERT INTO learned_candidates (dedup_key, kind, category, lesson_or_cause, relation, effect, confidence, source_loop, source_ref, status, created_at)
            VALUES ('k1', 'rule', 'gaming', 'stub lesson', '', '', 0.6, 'intel', ?, 'pending', '2026-12-01')
            """,
            (f"intel_node:{stub['id']}",),
        )
        lconn.commit()
    finally:
        lconn.close()

    # Populate review queue (dry_run=False, never deletes automatically)
    run = engine.curation.run_curation_cycle(mode="on_demand", dry_run=False, use_stage_b=True, use_llm=False)
    assert run["permanent_deletions_executed"] == 0
    assert engine.get_node(stub["id"]) is not None

    queue = engine.curation.list_review_queue(recommendation="REMOVE_CANDIDATE")
    assert queue["total"] == 1
    qid = queue["items"][0]["queue_id"]

    # Approving without explicit confirm_permanent_removal MUST fail
    try:
        engine.curation.decide_queue_item(qid, decision="approve", confirm_permanent_removal=False)
        assert False, "Expected ValueError when confirm_permanent_removal is False"
    except ValueError as exc:
        assert "confirm_permanent_removal" in str(exc)

    # Explicit human approval executes coordinated permanent removal
    res = engine.curation.decide_queue_item(
        qid,
        decision="approve",
        actor="owner",
        confirm_permanent_removal=True,
        vector_engine=fake_vec,
        learning_engine=learner,
    )
    assert res["ok"] is True
    assert res["decision_status"] == "executed"
    assert res["result"]["reconciliation_status"] == "complete"
    assert engine.get_node(stub["id"], include_archived=True) is None
    assert engine.get_node(unrelated["id"]) is not None
    assert f"intel_node:{stub['id']}" in fake_vec.deleted_keys

    # Verify derived learning record was removed
    lconn = learner._connect()
    try:
        left = lconn.execute("SELECT COUNT(*) FROM learned_candidates WHERE source_ref LIKE ?", (f"%intel_node:{stub['id']}%",)).fetchone()[0]
        assert left == 0
    finally:
        lconn.close()

    # Verify tombstone stores hashes only (NOT full deleted content) and blocks silent re-ingestion
    conn = engine._connect()
    try:
        tomb = conn.execute("SELECT * FROM knowledge_tombstones WHERE original_node_id = ?", (stub["id"],)).fetchone()
        assert tomb is not None
        assert "Short broken stub." not in json.dumps(dict(tomb))
    finally:
        conn.close()

    op, blocked = engine.upsert_canonical_node(
        topic_key="broken-stub-entry",
        category="gaming",
        title="Broken stub",
        summary="Short broken stub.",
        key_facts=[],
        source={"url": "", "domain": "", "trust_score": 0.5},
    )
    assert op == "tombstoned"
    assert blocked["tombstoned"] is True


def test_stale_approval_protected_guard_and_partial_failure_reconciliation(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    stub1 = _seed_node(
        engine,
        topic_key="stale-stub",
        category="gaming",
        title="Stale stub one",
        summary="Short stub.",
        url="",
        key_facts=[],
    )
    stub2 = _seed_node(
        engine,
        topic_key="protected-stub",
        category="gaming",
        title="Protected stub two",
        summary="Short stub two.",
        url="",
        key_facts=[],
    )
    stub3 = _seed_node(
        engine,
        topic_key="partial-fail-stub",
        category="gaming",
        title="Partial fail stub three",
        summary="Short stub three.",
        url="",
        key_facts=[],
    )

    engine.curation.run_curation_cycle(mode="on_demand", dry_run=False, use_stage_b=True, use_llm=False)
    queue = {item["node_id"]: item["queue_id"] for item in engine.curation.list_review_queue(recommendation="REMOVE_CANDIDATE")["items"]}

    # 1. Modify stub1 after review -> stale approval MUST be blocked
    conn = engine._connect()
    try:
        conn.execute("UPDATE canonical_nodes SET summary = 'Updated with real details later.', content_hash = 'changed_hash_123' WHERE id = ?", (stub1["id"],))
        conn.commit()
    finally:
        conn.close()
    res1 = engine.curation.decide_queue_item(queue[stub1["id"]], decision="approve", confirm_permanent_removal=True)
    assert res1["ok"] is False
    assert res1["decision_status"] == "stale"
    assert engine.get_node(stub1["id"]) is not None

    # 2. Protect stub2 after review -> protected guard MUST block deletion
    engine.set_node_protection(stub2["id"], True, "Newly protected by owner")
    res2 = engine.curation.decide_queue_item(queue[stub2["id"]], decision="approve", confirm_permanent_removal=True)
    assert res2["ok"] is False
    assert res2["result"]["blocked_protected"] is True
    assert engine.get_node(stub2["id"]) is not None

    # 3. Partial failure on Qdrant delete -> marks partial, then reconcile_tombstones retries safely
    failing_vec = _FakeVectorEngine(fail_delete=True)
    res3 = engine.curation.decide_queue_item(
        queue[stub3["id"]],
        decision="approve",
        confirm_permanent_removal=True,
        vector_engine=failing_vec,
    )
    assert res3["ok"] is False
    assert res3["result"]["reconciliation_status"] == "partial"

    healthy_vec = _FakeVectorEngine(fail_delete=False)
    rec = engine.curation.reconcile_tombstones(vector_engine=healthy_vec)
    assert rec["ok"] is True
    assert rec["reconciled"] == 1
    assert f"intel_node:{stub3['id']}" in healthy_vec.deleted_keys


def test_bulk_decisions_unauthorized_api_rejection_and_usage_telemetry(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, api_token="secret-operator-token", dist_dir="")
    client = TestClient(app)
    engine = app.state.ctx.intel_engine

    n1 = _seed_node(
        engine,
        topic_key="bulk-temp-1",
        category="crypto",
        title="Solana intraday candle",
        summary="Brief intraday move in Solana perpetual funding rates.",
        url="https://markets.example.test/sol",
        ttl_days=0,
    )
    n2 = _seed_node(
        engine,
        topic_key="bulk-temp-2",
        category="crypto",
        title="Ethereum gas fee spike",
        summary="Short-lived Ethereum mainnet gas spike during NFT mint.",
        url="https://markets.example.test/eth",
        ttl_days=0,
    )
    conn = engine._connect()
    try:
        conn.execute("UPDATE canonical_nodes SET ttl_expires_at = '2000-01-01 00:00:00 WIB' WHERE id IN (?, ?)", (n1["id"], n2["id"]))
        conn.commit()
    finally:
        conn.close()

    # Unauthorized request MUST be rejected with 401
    unauth = client.post("/api/intel/curation/run", json={"dry_run": False})
    assert unauth.status_code == 401

    headers = {"Authorization": "Bearer secret-operator-token"}
    r_run = client.post("/api/intel/curation/run", json={"dry_run": False, "use_stage_b": True}, headers=headers)
    assert r_run.status_code == 200
    assert r_run.json()["ok"] is True

    r_q = client.get("/api/intel/curation/queue?recommendation=ARCHIVE", headers=headers)
    assert r_q.status_code == 200
    qids = [item["queue_id"] for item in r_q.json()["items"]]
    assert len(qids) == 2

    # Bulk approve reversible archival
    r_bulk = client.post(
        "/api/intel/curation/queue/bulk-decide",
        json={"queue_ids": qids, "decision": "approve"},
        headers=headers,
    )
    assert r_bulk.status_code == 200
    assert r_bulk.json()["succeeded"] == 2
    assert engine.get_node(n1["id"], include_archived=True)["status"] == "archived"

    # Usage telemetry distinguishes cited/applied vs irrelevant_retrieval
    tel = record_answer_knowledge_telemetry(
        tmp_path,
        [
            {"id": n1["id"], "title": "Solana intraday candle", "url": "https://markets.example.test/sol"},
            {"id": n2["id"], "title": "Ethereum gas fee spike", "url": "https://markets.example.test/eth"},
        ],
        "According to https://markets.example.test/sol, the Solana intraday candle showed elevated funding.",
    )
    assert n1["id"] in tel["cited"]
    assert n1["id"] in tel["applied"]
    assert n2["id"] in tel["irrelevant_retrieval"]
