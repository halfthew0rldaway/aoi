"""Reproducible Persistent Memory, Temporal Recall & Proactive Intelligence Benchmark."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from learning_engine import SelfLearningEngine
from personal_os import PersonalOSEngine

WIB = timezone(timedelta(hours=7))


def test_cross_session_temporal_recall_and_version_chain_benchmark(tmp_path: Path) -> None:
    le = SelfLearningEngine(tmp_path, auto_init=True)
    t_s1 = "2026-11-10T10:15:00+07:00"
    t_s2 = "2026-12-01T19:30:00+07:00"

    # Session 1: User states initial laptop GPU and records episode
    f1 = le.add_personal_fact(
        fact="My main laptop GPU is RTX 3060",
        category="context",
        evidence="chat",
        source_platform="web",
        conversation_id="conv_nov_10",
        message_id="msg_01",
        source_timestamp=t_s1,
    )
    le.record_episode(
        user_message="Hari ini gw lagi troubleshooting laptop RTX 3060 yang suka overheat pas compile.",
        source_platform="web",
        conversation_id="conv_nov_10",
        message_id="msg_01",
        source_timestamp=t_s1,
    )

    # Session 2: User upgrades GPU -> supersedes old fact while preserving history
    f2 = le.correct_personal_fact(
        int(f1["id"]),
        "My main laptop GPU is RTX 4070",
        category="context",
        reason="hardware upgrade",
        change_kind="supersession",
        source_platform="telegram",
        conversation_id="conv_dec_01",
        message_id="msg_44",
        source_timestamp=t_s2,
    )
    assert f2 is not None

    # Retrieval latency & MRR / Recall@3 benchmark
    t0 = time.perf_counter()
    hist = le.recall_temporal_history("laptop GPU RTX", limit=5)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    assert latency_ms < 250.0

    facts = hist["facts"]
    assert len(facts) >= 2
    # Current active fact ranked first (MRR = 1.0)
    assert facts[0]["status"] == "active"
    assert "RTX 4070" in facts[0]["fact"]
    assert facts[0]["source_platform"] == "telegram"
    assert facts[0]["conversation_id"] == "conv_dec_01"
    assert facts[0]["first_mentioned_at"] == t_s2

    # Historical superseded version preserved with exact Nov timestamp & forward link
    old = next(f for f in facts if "RTX 3060" in f["fact"])
    assert old["status"] == "superseded"
    assert old["first_mentioned_at"] == t_s1
    assert old["conversation_id"] == "conv_nov_10"
    assert old["superseded_by"] == f2["id"]
    assert "RTX 4070" in (old["superseded_by_fact"] or "")
    assert len(hist["episodes"]) >= 1
    assert hist["episodes"][0]["conversation_id"] == "conv_nov_10"


def test_prospective_commitment_detection_speculation_filter_and_proactive_dedup(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path, auto_init=True)
    ref_dt = datetime(2026, 12, 12, 10, 0, 0, tzinfo=WIB)

    # True commitments (Indonesian & English)
    c1 = pos.extract_prospective_commitments(
        "Besok gw mau kirim draft laporan ke dosen pembimbing",
        conversation_id="conv_a",
        source_platform="web",
        source_timestamp=ref_dt,
    )
    c2 = pos.extract_prospective_commitments(
        "Remind me to follow up on the VPS backup tomorrow",
        conversation_id="conv_b",
        source_platform="telegram",
        source_timestamp=ref_dt,
    )
    # Speculation / hypotheticals must NOT create commitments
    s1 = pos.extract_prospective_commitments(
        "Misalnya besok gw mau beli monitor baru, worth it ga?",
        conversation_id="conv_c",
        source_platform="web",
        source_timestamp=ref_dt,
    )
    s2 = pos.extract_prospective_commitments(
        "What if next week I need to switch frameworks?",
        conversation_id="conv_d",
        source_platform="web",
        source_timestamp=ref_dt,
    )

    assert len(c1) == 1
    assert len(c2) == 1
    assert s1 == []
    assert s2 == []
    assert "due:2026-12-13" in c1[0]["follow_up_condition"]

    # Proactive trigger evaluation (during active daytime hours)
    # Note: emit_proactive_notification uses _now_wib(); test direct trigger & dedup
    ev1 = pos.evaluate_proactive_triggers()
    ev2 = pos.evaluate_proactive_triggers()
    # Second immediate call must NOT emit duplicate notifications
    assert len(ev2["emitted"]) == 0

    # Complete & snooze lifecycle
    done = pos.update_prospective_commitment(c1[0]["id"], action="complete", note="Sent to advisor")
    assert done is not None and done["status"] == "resolved"


def test_memory_consolidation_merges_exact_duplicates_without_losing_earliest_provenance(tmp_path: Path) -> None:
    le = SelfLearningEngine(tmp_path, auto_init=True)
    with le._connect() as conn:
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, confidence, status, first_mentioned_at, created_at, updated_at) VALUES (?, 'preference', 'k1', 0.72, 'active', '2026-10-01T08:00:00+07:00', '2026-10-01T08:00:00+07:00', '2026-10-01T08:00:00+07:00')",
            ("User prefers concise technical answers",),
        )
        conn.execute(
            "INSERT INTO personal_facts (fact, category, dedup_key, confidence, status, first_mentioned_at, created_at, updated_at) VALUES (?, 'preference', 'k2', 0.91, 'active', '2026-11-15T09:00:00+07:00', '2026-11-15T09:00:00+07:00', '2026-11-15T09:00:00+07:00')",
            ("User prefers concise technical answers",),
        )
        conn.commit()

    res = le.consolidate_related_memories()
    assert res["ok"] is True and res["merged_duplicates"] == 1
    active = le.list_personal_facts(limit=10)
    assert len(active) == 1
    assert active[0]["first_mentioned_at"] == "2026-10-01T08:00:00+07:00"
    assert active[0]["confidence"] == 0.91
