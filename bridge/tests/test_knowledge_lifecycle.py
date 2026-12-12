"""Tests for AOI / Friday Autonomous Knowledge Lifecycle, Classification & Self-Cleaning System."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from friday_api import create_app
from knowledge_lifecycle import KnowledgeLifecycleEngine
from learning_engine import SelfLearningEngine

WIB = timezone(timedelta(hours=7))


def test_classification_safety_overrides_and_health_scoring(tmp_path: Path) -> None:
    le = SelfLearningEngine(tmp_path, auto_init=True)
    engine = KnowledgeLifecycleEngine(le)
    now = datetime.now(WIB)

    # 1. Protected/secret-bearing record must ALWAYS be Level 1 regardless of age
    old_ts = (now - timedelta(days=365)).isoformat(timespec="seconds")
    prot_eval = engine.evaluate_item(
        {"fact": "API key sk-1234567890abcdef1234", "category": "context", "timestamp": old_ts, "times_recalled": 0},
        item_type="fact",
        now_dt=now,
    )
    assert prot_eval["level"] == 1
    assert prot_eval["recommended_action"] == "protect"

    # 2. Old decision with zero recent recalls must stay Level 2 (not deleted just for age)
    dec_eval = engine.evaluate_item(
        {"fact": "Chose SQLite WAL for VPS reliability", "category": "decision", "timestamp": old_ts, "times_recalled": 0},
        item_type="fact",
        now_dt=now,
    )
    assert dec_eval["level"] == 2

    # 3. Item with active dependencies must never auto-quarantine
    dep_eval = engine.evaluate_item(
        {"fact": "Base node", "category": "context", "timestamp": old_ts},
        item_type="fact",
        dependencies_count=2,
        now_dt=now,
    )
    assert dep_eval["level"] <= 2

    # 4. Expired temporary context -> Level 5 auto_quarantine
    exp_eval = engine.evaluate_item(
        {
            "fact": "Remind me about today's 3pm standup",
            "category": "temporary",
            "valid_to": (now - timedelta(days=2)).isoformat(timespec="seconds"),
            "timestamp": old_ts,
        },
        item_type="fact",
        now_dt=now,
    )
    assert exp_eval["level"] == 5
    assert exp_eval["recommended_action"] == "auto_quarantine"


def test_lifecycle_duplicate_quarantine_restore_delayed_review_and_purge(tmp_path: Path) -> None:
    le = SelfLearningEngine(tmp_path, auto_init=True)
    engine = KnowledgeLifecycleEngine(le)
    now = datetime.now(WIB)
    old_ts = (now - timedelta(days=120)).isoformat(timespec="seconds")

    with le._connect() as conn:
        # Insert canonical + exact duplicate
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, evidence_quality, sensitivity, status, created_at, updated_at) VALUES (?, 'context', 'dk_ui_1', 'explicit_user', 'normal', 'active', ?, ?)",
            ("User prefers dark matte UI", old_ts, old_ts),
        )
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, evidence_quality, sensitivity, status, created_at, updated_at) VALUES (?, 'context', 'dk_ui_2', 'explicit_user', 'normal', 'active', ?, ?)",
            ("User prefers dark matte UI", old_ts, old_ts),
        )
        # Insert protected fact (must survive everything)
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, evidence_quality, sensitivity, status, created_at, updated_at) VALUES (?, 'identity', 'dk_id_1', 'explicit_user', 'protected', 'active', ?, ?)",
            ("Primary owner is Bleu", old_ts, old_ts),
        )
        # Insert low-value hypothesis (Level 4 review candidate)
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, evidence_quality, sensitivity, confidence, status, created_at, updated_at) VALUES (?, 'context', 'dk_hyp_1', 'hypothesis', 'normal', 0.35, 'active', ?, ?)",
            ("Maybe test random ephemeral note", old_ts, old_ts),
        )
        # Insert expired temporary item (Level 5 immediate quarantine)
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, evidence_quality, sensitivity, valid_to, status, created_at, updated_at) VALUES (?, 'temporary', 'dk_tmp_1', 'model_inference', 'normal', ?, 'active', ?, ?)",
            ("Old temporary meeting note", (now - timedelta(days=1)).isoformat(timespec="seconds"), old_ts, old_ts),
        )

    res1 = engine.run_lifecycle_cycle(batch_limit=20, now_dt=now)
    assert res1["ok"] is True
    assert res1["assessed"] == 5
    # Duplicate + expired temporary -> 2 quarantined
    assert res1["quarantined"] >= 2
    assert res1["queued_for_review"] >= 1

    ov1 = engine.get_overview()
    assert ov1["counts"]["quarantined"] >= 2
    assert ov1["counts"]["pending_review"] >= 1

    # Restore one quarantined item
    q_item = ov1["quarantined_items"][0]
    restored = engine.apply_user_action(q_item["item_type"], q_item["item_id"], "restore")
    assert restored["ok"] is True

    # Advance time past review_days (8 days) AND quarantine_hours (80 hours) -> delayed reassessment + purge
    future = now + timedelta(days=8)
    res2 = engine.run_lifecycle_cycle(batch_limit=20, now_dt=future)
    assert res2["reassessed_reviews"] >= 1
    assert res2["purged"] >= 1
    assert res2["bytes_reclaimed"] > 0

    ov2 = engine.get_overview()
    assert ov2["counts"]["automatically_cleaned"] >= 1
    # Protected identity fact must still be active
    with le._connect() as conn:
        row = conn.execute("SELECT status FROM personal_facts WHERE fact = 'Primary owner is Bleu'").fetchone()
        assert row is not None and row["status"] == "active"


def test_lifecycle_api_endpoints(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-token")
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    ov = client.get("/api/learning/lifecycle/overview", headers=headers)
    assert ov.status_code == 200 and ov.json()["ok"] is True

    cfg = client.post(
        "/api/learning/lifecycle/config",
        headers=headers,
        json={"review_days": 10, "quarantine_hours": 48, "auto_purge_paused": True},
    )
    assert cfg.status_code == 200
    assert cfg.json()["config"]["auto_purge_paused"] is True

    run_res = client.post("/api/learning/lifecycle/run", headers=headers, json={"batch_limit": 20})
    assert run_res.status_code == 200 and run_res.json()["ok"] is True
