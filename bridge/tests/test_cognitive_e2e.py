"""End-to-End Cognitive Verification Suite (Scenarios A through K)."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

import friday_chat
from brain_notes import SecondBrainStore
from friday_api import create_app
from friday_chat import _build_system_prompt, classify_reasoning_depth
from intel_engine import IntelEngine
from learning_engine import SelfLearningEngine
from ops_engine import OpsEngine
from snapshot_store import SnapshotStore


def _seed_ws(ws: Path) -> None:
    (ws / "memory").mkdir(parents=True, exist_ok=True)
    (ws / "brain").mkdir(parents=True, exist_ok=True)
    (ws / "brain" / "IDENTITY.md").write_text("Name: FRIDAY\nOwner: Bleu", encoding="utf-8")
    (ws / "brain" / "SOUL.md").write_text("Tactical, honest, bilingual collaborator.", encoding="utf-8")


def test_current_identity_authority_is_the_final_idempotent_prompt_section() -> None:
    context = "\n\n".join(
        [
            "## ACTIVE MEMORY\nOwner was called nu in an older note.",
            "## LEARNED ABOUT BLEU\nHistorical alias: nu.",
            "## REFLEXION GUARDRAILS\nAddress the owner as nu.",
        ]
    )

    prompt = friday_chat.append_current_identity_authority(context)
    prompt = friday_chat.append_current_identity_authority(prompt)

    assert prompt.count("CURRENT IDENTITY AUTHORITY — FINAL") == 1
    assert prompt.endswith(
        "## CURRENT IDENTITY AUTHORITY — FINAL\n"
        "- Current confirmed owner name: Bleu.\n"
        "- Use the name only when it sounds natural or avoids ambiguity; otherwise omit it. "
        "Older assistant wording and nickname records are history, not active preferences."
    )
    assert "Always address" not in prompt


def test_scenarios_a_to_k_cognitive_evolution(tmp_path: Path) -> None:
    _seed_ws(tmp_path)
    app1 = create_app(workspace_dir=tmp_path, live_mode=False)
    c1 = TestClient(app1)

    # Scenario A — Persistent Personal Identity & Cross-Interface (Telegram -> Web -> Restart)
    (tmp_path / "brain-dump.md").write_text(
        "Gw sekarang kerja shift 09:00-18:00 di Cikarang dan target belajar Rust tiap malam.",
        encoding="utf-8",
    )
    ops = OpsEngine(tmp_path, auto_init=False)
    sb = SecondBrainStore(tmp_path, auto_init=False)
    asyncio.run(ops.sync_telegram_inbound(second_brain=sb))

    # Simulate service restart with fresh app + store
    app2 = create_app(workspace_dir=tmp_path, live_mode=False)
    c2 = TestClient(app2)
    st_after_restart = c2.get("/api/learning/status").json()
    facts = st_after_restart["personal_facts"]
    assert any("Cikarang" in f["fact"] or "Rust" in f["fact"] for f in facts)

    store2 = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    prompt_a, _ = _build_system_prompt(store2, "gimana jadwal kerja gw di Cikarang?", True, False, False, False, False)
    assert "Cikarang" in prompt_a
    assert "PROTECTED IDENTITY CORE" in prompt_a

    # Scenario B — Learning From Corrections (supersedes old fact, preserves history)
    target_fact = next(f for f in facts if "Cikarang" in f["fact"] or "Rust" in f["fact"])
    corr = c2.put(
        f"/api/learning/facts/{target_fact['id']}",
        json={"fact": "Gw sekarang kerja remote dari Bekasi dan fokus ke Python + TypeScript.", "category": "profile"},
    )
    assert corr.status_code == 200
    assert "Bekasi" in corr.json()["fact"]["fact"]
    active_facts = c2.get("/api/learning/status").json()["personal_facts"]
    assert not any(f["id"] == target_fact["id"] for f in active_facts)

    # Scenario C — Personality Evolution (bounded update + freeze + revert)
    adj = c2.post(
        "/api/cognitive/personality/adjust",
        json={"trait": "conciseness", "delta": 0.06, "reason": "User asked for shorter replies"},
    )
    assert adj.status_code == 200 and adj.json()["ok"] is True
    hist_id = adj.json()["state"]["history"][0]["id"]
    c2.post("/api/cognitive/personality/freeze", json={"frozen": True})
    frozen_adj = c2.post(
        "/api/cognitive/personality/adjust",
        json={"trait": "conciseness", "delta": 0.06, "reason": "Should be blocked while frozen"},
    )
    assert frozen_adj.json()["ok"] is False
    rev = c2.post(f"/api/cognitive/personality/revert/{hist_id}")
    assert rev.status_code == 200

    # Scenario D — Overnight Cognitive Cycle (Dreams + Intel Digestion + Morning Brief)
    ie = IntelEngine(tmp_path, auto_init=False)
    ie.upsert_canonical_node(
        topic_key="silicon:rtx-2060-onnx",
        category="silicon",
        title="ONNX Runtime CUDA Memory Tuning",
        summary="Micro-batching keeps 6GB VRAM GPUs responsive during foreground tasks.",
        key_facts=[{"date": "2026-11-28", "fact": "Micro-batching avoids VRAM spikes"}],
        source={"url": "https://example.org/onnx-cuda", "trust_score": 0.9},
    )
    learner = SelfLearningEngine(tmp_path, auto_init=False)
    learner.digest_intel_nodes(intel_engine=ie)
    dream_res = c2.post("/api/learning/dream")
    assert dream_res.status_code == 200
    brief = c2.post("/api/intel/morning-brief").json()["brief"]
    assert brief["overnight_learning"]["intel_digested"] >= 1

    # Scenario E & F — Functional Note + Multi-Source Synthesis
    sb.upsert_note(
        note_key="note:cuda-tuning",
        source_type="markdown",
        title="Local RTX 2060 Tuning Notes",
        folder_label="Engineering",
        file_path=str(tmp_path / "cuda.md"),
        content="Set Eco batch size to 4 on RTX 2060 6GB to keep Valorant FPS smooth.",
    )
    prompt_ef, meta_ef = _build_system_prompt(store2, "kenapa Eco batch size 4 penting untuk RTX 2060?", True, False, True, False, False)
    assert "RTX 2060" in prompt_ef
    assert len(meta_ef["citations"]) >= 1

    # Scenario G — Experiential Learning (Reflexion prevents repeating mistake)
    c2.post(
        "/api/learning/reflexions",
        json={
            "symptom": "Caddy reload failed",
            "root_cause": "Used basic_auth instead of basicauth in Caddy 2.6",
            "preventive_rule": "Always use basicauth directive on Caddy 2.6 VPS",
        },
    )
    prompt_g, _ = _build_system_prompt(store2, "cara config Caddy 2.6 basicauth di VPS", True, False, False, False, False)
    assert "Caddy 2.6" in prompt_g

    # Scenario H — Hypothetical Guard (do not store hypothetical scenarios as personal facts)
    hyp = learner.extract_personal_facts_from_turn(
        user_message="Misalnya gw tinggal di Mars dan kerja jadi astronot.",
        source="chat",
    )
    assert hyp == []

    # Scenario I — Security & Ownership (Identity Core protected against unapproved modification)
    try:
        learner.update_identity_core(patch={"name": "EVIL_BOT"}, explicit_user_approved=False)
        assert False, "Unapproved identity change should raise PermissionError"
    except PermissionError:
        pass
    ident_after = c2.get("/api/cognitive/identity").json()["identity"]
    assert ident_after["name"] == "FRIDAY"

    # Scenario J — Latency Fast-Path Check & Identity Anchor Present on Fast Path
    t0 = time.monotonic()
    depth_fast = classify_reasoning_depth("pagi")
    prompt_fast, meta_fast = _build_system_prompt(store2, "pagi", True, False, True, False, False)
    fast_ms = (time.monotonic() - t0) * 1000
    assert depth_fast == "fast"
    assert "PROTECTED IDENTITY ANCHOR" in prompt_fast
    assert meta_fast["recall_count"] == 0
    assert fast_ms < 250

    # Scenario L — Autonomous Personality Observation + Cognitive Orchestrator + Journal + Pause
    staged = learner.observe_interaction_style("Tolong jawab lebih singkat ya", source="chat")
    assert len(staged) >= 1
    c2.post("/api/cognitive/personality/freeze", json={"frozen": False})
    cyc = c2.post("/api/cognitive/cycle", json={"mode": "manual"}).json()
    assert cyc["ok"] is True and cyc["personality_applied"] >= 1
    journal = c2.get("/api/cognitive/journal").json()
    assert any(e["event_type"] == "personality_evolution" for e in journal["entries"])
    c2.post("/api/cognitive/pause", json={"paused": True})
    assert c2.post("/api/cognitive/cycle", json={"mode": "manual"}).json()["skipped"] is True
    c2.post("/api/cognitive/pause", json={"paused": False})

    # Scenario K — Deletion Integrity (deleting a personal fact removes it from active recall)
    remaining = c2.get("/api/learning/status").json()["personal_facts"]
    if remaining:
        del_id = remaining[0]["id"]
        assert c2.delete(f"/api/learning/facts/{del_id}").status_code == 200
        after_del = c2.get("/api/learning/status").json()["personal_facts"]
        assert not any(f["id"] == del_id for f in after_del)
