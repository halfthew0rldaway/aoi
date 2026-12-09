"""End-to-end acceptance tests for Continuous Intelligence, Intent Continuity,
Closed-Loop Outcome Learning, Knowledge Evolution, Semantic Diff, and
Counterfactual Analysis.
"""

from __future__ import annotations

import sys
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from cognitive_continuity import (
    classify_user_command,
    compute_semantic_diff,
    evaluate_contextual_dnd,
    evaluate_counterfactual,
    resolve_personal_vocabulary,
    select_research_depth,
)
from learning_engine import SelfLearningEngine
from personal_os import PersonalOSEngine


def test_intent_continuity_and_reassessment(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)

    # Conversation A: exploring
    i1 = pos.upsert_intention(
        objective="Find a cost-effective AI coding subscription",
        status="exploring",
        entities=["ai-coding", "subscription"],
        conversation_id="conv-a",
        requirements=["Good Indonesian + TypeScript support"],
    )
    assert i1["status"] == "exploring"
    assert i1["conversation_ids"] == ["conv-a"]

    # Conversation B: add budget constraint & decide
    i2 = pos.upsert_intention(
        intention_id=i1["id"],
        objective="Find a cost-effective AI coding subscription",
        status="decided",
        conversation_id="conv-b",
        constraints=["Max $20/month"],
        decisions=[{"choice": "Provider X", "reason": "Best rate limit per dollar"}],
    )
    assert i2["status"] == "decided"
    assert set(i2["conversation_ids"]) == {"conv-a", "conv-b"}
    assert "Max $20/month" in i2["constraints"]

    # Unrelated intention stays separate
    other = pos.upsert_intention(
        objective="Diagnose Fedora laptop random shutdown",
        status="active",
        conversation_id="conv-c",
    )
    assert other["id"] != i1["id"]

    # New pricing evidence suggests reassessment without auto-reversing
    reassessed = pos.reassess_intention(
        i1["id"],
        new_evidence="Provider X doubled pricing to $40/month",
        changed_circumstances="Exceeds $20/month budget constraint",
    )
    assert reassessed is not None
    assert reassessed["status"] == "reconsideration_suggested"
    assert len(reassessed["evidence"]) == 1


def test_open_loops_and_context_rehydration(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    intent = pos.upsert_intention(
        objective="Prepare Sempro slides for TA",
        status="active",
        conversation_id="conv-sempro",
        requirements=["Include methodology diagram"],
    )
    loop = pos.upsert_open_loop(
        title="Verify KULON submission deadline for Sempro draft",
        loop_type="pending_decision",
        intention_id=intent["id"],
        conversation_id="conv-sempro",
        pending_dependency="Advisor email reply",
    )
    assert loop["status"] == "open"

    # Rehydrate compact context without injecting full history
    bundle = pos.rehydrate_context("lanjut yang kemarin soal sempro", max_chars=600)
    assert len(bundle["intentions"]) == 1
    assert len(bundle["open_loops"]) == 1
    assert "Sempro" in bundle["prompt_block"]
    assert len(bundle["prompt_block"]) <= 600

    # Resolve & reopen
    resolved = pos.resolve_open_loop(loop["id"], status="resolved", note="Advisor confirmed Friday")
    assert resolved is not None and resolved["status"] == "resolved"
    assert pos.list_open_loops(status="open") == []

    reopened = pos.resolve_open_loop(loop["id"], status="open", note="Deadline moved")
    assert reopened is not None and reopened["status"] == "open"


def test_closed_loop_execution_vs_outcome_learning(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    learner = SelfLearningEngine(tmp_path)

    # Action succeeded, but real-world outcome is awaiting confirmation
    out = pos.record_outcome(
        ref_type="troubleshooting",
        ref_id="laptop-shutdown-1",
        objective="Stop Fedora laptop unexpected shutdowns",
        success_criteria="No unexpected shutdown for 48h under load",
        execution_status="succeeded",
        outcome_status="awaiting_feedback",
        actions=["Suggested kernel parameter pcie_aspm=off"],
    )
    assert out["execution_status"] == "succeeded"
    assert out["outcome_status"] == "awaiting_feedback"

    # User reports issue persists -> updates outcome & records bounded reflexion
    updated = pos.update_outcome_feedback(
        out["id"],
        outcome_status="not_achieved",
        user_feedback="Laptop still shut down after 2 hours",
        lesson_learned="pcie_aspm=off alone did not resolve Fedora thermal/EC shutdown; check thermal logs next",
        learning_engine=learner,
    )
    assert updated is not None
    assert updated["outcome_status"] == "not_achieved"
    lessons = learner.list_reflexions(limit=10)
    assert any("pcie_aspm=off" in (l.get("preventive_rule") or l.get("lesson") or "") for l in lessons)


def test_living_dossier_evolution_and_dependencies(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    dossier = pos.create_research_dossier(
        topic="Local AI inference on 8GB VRAM",
        summary="4-bit GGUF Q4_K_M is optimal for 7B-8B models.",
    )
    seed = pos.evolve_research_dossier(
        dossier["id"],
        finding="Q4_K_M fits comfortably in 6 GB VRAM.",
        source_url="https://example.com/vram",
        classification="new_info",
    )
    assert seed is not None and seed["delta_applied"] is True
    # Redundant duplicate is rejected
    dup = pos.evolve_research_dossier(
        dossier["id"],
        finding="Q4_K_M fits comfortably in 6 GB VRAM.",
        classification="corroborates",
    )
    assert dup is not None and dup["delta_applied"] is False

    # Meaningful revision preserves historical conclusion
    evolved = pos.evolve_research_dossier(
        dossier["id"],
        finding="IQ4_XS quantization improves context length by ~18% on 8GB cards.",
        source_url="https://example.com/iq4",
        classification="revises_conclusion",
        revised_conclusion="IQ4_XS now edges out Q4_K_M when long context is required.",
    )
    assert evolved is not None and evolved["delta_applied"] is True
    assert "Previous conclusion preserved" in evolved["summary"]

    # Dependency tracking
    dep = pos.upsert_dependency(
        subject_type="task",
        subject_id="task-kulon-sync",
        depends_on_type="device",
        depends_on_id="windows-pc",
        status="waiting_device",
        reason="Requires Windows KULON worker online",
    )
    assert dep["status"] == "waiting_device"
    assert len(pos.list_dependencies(subject_id="task-kulon-sync")) == 1


def test_salience_source_trust_contradictions_and_curiosity(tmp_path: Path) -> None:
    learner = SelfLearningEngine(tmp_path)

    # Rarely accessed protected/decision fact retains high salience
    rare_decision = {
        "fact": "Selected Ariaseta DeepSeek V4.1 Flash for primary AOI routing",
        "category": "decision",
        "evidence_quality": "explicit_user",
        "times_recalled": 0,
        "status": "active",
    }
    trivial_inference = {
        "fact": "User might like dark blue",
        "category": "context",
        "evidence_quality": "model_inference",
        "times_recalled": 12,
        "status": "active",
    }
    assert learner.compute_memory_salience(rare_decision, active_project_terms=["AOI"]) > learner.compute_memory_salience(trivial_inference)

    # Domain-specific source trust
    for _ in range(3):
        st = learner.record_source_trust(domain="docs.python.org", topic_scope="python", outcome="verified")
    assert st["trust_tier"] == "high_authority"
    bad = learner.record_source_trust(domain="rumor-blog.example", topic_scope="hardware", outcome="retracted")
    bad = learner.record_source_trust(domain="rumor-blog.example", topic_scope="hardware", outcome="retracted")
    assert bad["trust_tier"] == "low_reliability"

    # Contradiction inbox
    c = learner.record_contradiction(
        domain="aoi_architecture",
        claim_a="Caddy 2.6 supports vars directive",
        claim_b="Caddy 2.6.2 does not support vars; resolve placeholders inline",
        source_a="old_note",
        source_b="production_audit",
    )
    assert len(learner.list_contradictions(status="open")) == 1
    res = learner.resolve_contradiction(c["id"], action="superseded", note="Production Caddy 2.6.2 verified")
    assert res is not None and res["status"] == "superseded"
    assert learner.list_contradictions(status="open") == []

    # Curiosity gap prioritization favors active project relevance
    learner._add_gap(topic="Random historical trivia", reason="unanswered", source_ref="chat", priority=2)
    learner._add_gap(topic="KULON Moodle AJAX session expiry", reason="recurring error", source_ref="kulon", priority=2)
    ranked = learner.prioritize_knowledge_gaps(active_project_terms=["KULON", "AOI"])
    assert ranked[0]["topic"].startswith("KULON")
    assert ranked[0]["project_relevant"] is True


def test_command_vocab_depth_semantic_diff_counterfactual_and_dnd() -> None:
    # Command understanding (ID + EN)
    assert classify_user_command("Friday, lanjut yang kemarin")["command_kind"] == "resume_open_loop"
    assert classify_user_command("Pantau harga laptop ini")["command_kind"] == "monitoring"
    assert classify_user_command("Ingetin gw nanti jam 8")["command_kind"] == "reminder"
    assert classify_user_command("Kerjain research-nya nanti malam")["command_kind"] == "scheduled_execution"
    opt_out = classify_user_command("Yang tadi jangan disimpen ya")
    assert opt_out["command_kind"] == "memory_opt_out"
    assert opt_out["suppress_memory_write"] is True
    cf_cmd = classify_user_command("What if I reduce my working hours?")
    assert cf_cmd["command_kind"] == "counterfactual"
    assert cf_cmd["is_hypothetical"] is True
    assert cf_cmd["suppress_memory_write"] is True

    # Personal vocabulary
    vocab = resolve_personal_vocabulary("Tolong cek deadline Sempro dan TA di KULON")
    terms = {v["term"] for v in vocab}
    assert {"sempro", "ta", "kulon"}.issubset(terms)

    # Research depth
    assert select_research_depth("What is HTTP 404?")["depth"] == "factual_quick"
    assert select_research_depth("Bandingin Next.js vs Astro")["depth"] == "comparison"
    assert select_research_depth("Systematic literature review on RAG")["depth"] == "literature_review"

    # Semantic diff ignores whitespace/timestamp churn, detects real deadline change
    no_change = compute_semantic_diff(
        "Submit proposal by 2026-12-15.\n2026-12-09T10:00:00Z",
        "  Submit   proposal by 2026-12-15.  \n2026-12-09T18:30:00Z",
    )
    assert no_change["material_change"] is False

    real_change = compute_semantic_diff(
        "Submit proposal by 2026-12-15. Include 3 references.",
        "Submit proposal by 2026-12-18. Include 5 references.",
    )
    assert real_change["material_change"] is True
    assert real_change["change_kind"] == "deadline_or_value_change"

    # Deterministic counterfactuals never fabricate missing hourly_rate
    wk = evaluate_counterfactual("weekly_hours", {"current_work_hours": 40, "new_work_hours": 30})
    assert wk["metrics"]["freed_hours_per_week"] == 10.0
    assert wk["metrics"]["estimated_monthly_income_delta"] is None
    assert len(wk["missing_inputs"]) == 1

    sub = evaluate_counterfactual(
        "subscription_compare",
        {"current_monthly": 20, "alternative_monthly": 10, "months": 12, "switching_cost": 15},
    )
    assert sub["metrics"]["horizon_delta"] == -105.0
    assert sub["metrics"]["breakeven_months"] == 1.5

    # Contextual DND
    assert evaluate_contextual_dnd(hour_wib=2)["action"] == "defer"
    assert evaluate_contextual_dnd(hour_wib=14, in_calendar_event=True)["action"] == "defer"
    assert evaluate_contextual_dnd(hour_wib=14, focus_mode=True)["action"] == "group_briefing"
    assert evaluate_contextual_dnd(hour_wib=2, urgency="urgent")["action"] == "deliver"
    assert evaluate_contextual_dnd(hour_wib=14, dismissed_before=True)["action"] == "suppress"
