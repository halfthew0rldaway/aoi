"""Tests for Contextual Phonetic Entity Resolution, Controlled Alias Learning & Proactive Non-Blocking Dialogue."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes_conversation import build_router
from conversation_coordinator import ConversationCoordinator
from phonetic_resolver import (
    ContextualPhoneticResolver,
    UserAliasStore,
    phonetic_similarity,
)


def test_phonetic_resolver_handles_accents_preserves_raw_and_blocks_false_or_destructive_rewrites(tmp_path: Path) -> None:
    store = UserAliasStore(tmp_path / "aliases.json")
    resolver = ContextualPhoneticResolver(store)

    # 1. British / Indonesian / American phonetic variations in application-launch context
    r_sportify = resolver.resolve("Open Sportify.")
    assert r_sportify.raw_transcript == "Open Sportify."
    assert r_sportify.normalized_transcript == "Open Spotify."
    assert r_sportify.action_tier == "auto_resolve"
    assert r_sportify.interpreted_intent == "launch_application(Spotify)"
    assert r_sportify.resolution_confidence >= 0.84
    assert r_sportify.resolved_entities[0].canonical == "Spotify"
    assert r_sportify.resolved_entities[0].changed is True

    r_spotifi = resolver.resolve("Could you open Spotifi?")
    assert r_spotifi.raw_transcript == "Could you open Spotifi?"
    assert "Spotify" in r_spotifi.normalized_transcript
    assert r_spotifi.action_tier == "auto_resolve"

    r_crumb = resolver.resolve("Open Crumb.")
    assert r_crumb.raw_transcript == "Open Crumb."
    assert r_crumb.phonetic_candidates[0].entity == "Google Chrome"
    assert r_crumb.action_tier in ("auto_resolve", "clarify")

    r_vscode = resolver.resolve("Open Visual Studio Code.")
    assert r_vscode.action_tier == "auto_resolve"
    assert r_vscode.interpreted_intent == "launch_application(Visual Studio Code)"

    # 2. Music context: multi-word phonetic split ("Alkaline Tree-O" -> "Alkaline Trio")
    r_alk = resolver.resolve("Play Alkaline Tree-O.")
    assert r_alk.raw_transcript == "Play Alkaline Tree-O."
    assert "Alkaline Trio" in r_alk.normalized_transcript
    assert r_alk.action_tier == "auto_resolve"

    # 3. Uncertain music phrase ("All Caught It") must NOT be blindly rewritten
    r_uncertain_music = resolver.resolve("Play All Caught It.")
    assert r_uncertain_music.raw_transcript == "Play All Caught It."
    assert r_uncertain_music.normalized_transcript == "Play All Caught It."
    assert r_uncertain_music.action_tier == "preserve_raw"

    # 4. False-correction protection: unrelated nonsense must preserve raw
    r_unknown = resolver.resolve("Open Xyzzqplonk.")
    assert r_unknown.normalized_transcript == "Open Xyzzqplonk."
    assert r_unknown.action_tier == "preserve_raw"

    # 5. Consequential/destructive safety guardrail: NEVER phonetically transform destructive commands!
    r_destructive = resolver.resolve("Delete Sportify.")
    assert r_destructive.normalized_transcript == "Delete Sportify."
    assert r_destructive.action_tier == "preserve_raw"

    # 6. Exact all-7-representations payload shape
    d = r_sportify.to_dict()
    for field in (
        "raw_transcript",
        "normalized_transcript",
        "phonetic_candidates",
        "resolved_entities",
        "interpreted_intent",
        "resolution_confidence",
        "resolution_reason",
    ):
        assert field in d


def test_controlled_user_alias_learning_and_crud_endpoints(tmp_path: Path) -> None:
    coord = ConversationCoordinator()
    coord.alias_store = UserAliasStore(tmp_path / "learned.json")
    coord.phonetic_resolver = ContextualPhoneticResolver(coord.alias_store)

    app = FastAPI()
    ctx = SimpleNamespace(conversation_coordinator=coord)
    app.include_router(build_router(ctx))  # type: ignore[arg-type]
    client = TestClient(app)

    # Unconfirmed mishear must NOT auto-save an alias
    r0 = client.post(
        "/api/conversation/utterance",
        json={"conversation_id": "conv-learn", "raw_transcript": "Open Blortify."},
    )
    assert r0.status_code == 200
    assert client.get("/api/conversation/aliases").json()["aliases"] == []

    # Explicit user correction ("Actually, I meant Spotify.") confirms & persists alias!
    # Seed a prior observed raw entity span first via a near-miss
    st = coord.get_or_create_state("conv-learn")
    st.last_raw_entity_span = "spottifey"
    st.last_entity_category = "application"

    r_corr = client.post(
        "/api/conversation/utterance",
        json={"conversation_id": "conv-learn", "raw_transcript": "Actually, I meant Spotify."},
    )
    assert r_corr.status_code == 200
    body = r_corr.json()
    assert body.get("learned_alias", {}).get("variant") == "spottifey"
    assert body.get("learned_alias", {}).get("canonical") == "Spotify"

    # Alias now listed, editable, and removable via CRUD API
    listed = client.get("/api/conversation/aliases").json()
    assert len(listed["aliases"]) == 1
    assert listed["aliases"][0]["confirmed"] is True

    # Reload from disk proves persistence
    reloaded = UserAliasStore(tmp_path / "learned.json")
    hit = reloaded.lookup("spottifey", "application")
    assert hit is not None and hit.canonical == "Spotify"

    # Delete alias works cleanly
    del_res = client.delete("/api/conversation/aliases/spottifey").json()
    assert del_res["removed"] is True
    assert client.get("/api/conversation/aliases").json()["aliases"] == []


def test_end_to_end_final_experience_sportify_to_alkaline_trio() -> None:
    async def _run() -> None:
        coord = ConversationCoordinator()
        launched: list[str] = []

        async def _fake_launch(task: Any, step: Any) -> dict[str, Any]:
            target = str(step.args.get("target") or "")
            launched.append(target)
            return {"ok": True, "summary": f"{target} is open.", "evidence": {"app": target, "verified": True}}

        async def _fake_music_search(task: Any, step: Any) -> dict[str, Any]:
            return {
                "ok": True,
                "summary": "Found 1 match: Radio (5:23)",
                "evidence": {
                    "ok": True,
                    "source": "itunes_catalog",
                    "candidates": [
                        {
                            "track_name": "Radio",
                            "artist_name": "Alkaline Trio",
                            "album_name": "Damnesia",
                            "duration_sec": 323.2,
                            "duration_label": "5:23",
                        }
                    ],
                },
            }

        coord.register_executor("local.launch_app", _fake_launch)
        coord.register_executor("bridge.music.search", _fake_music_search)

        # 1) Wake acknowledgement (fast, varied, non-blocking wake_ack mode)
        wake = coord.handle_wake_detected(conversation_id="conv-e2e", client_id="desk-1", detect_ms=11.0)
        assert wake["ok"] is True
        assert wake["mode"] == "wake_ack"
        assert wake["keep_listening"] is True
        assert wake["dialogue"]["mode"] == "wake_ack"

        # 2) User says accented "Could you open Sportify?" -> resolves to Spotify, non-blocking short_ack!
        u1 = await coord.handle_utterance(
            conversation_id="conv-e2e",
            raw_transcript="Could you open Sportify?",
            client_id="desk-1",
        )
        assert u1["recognition"]["raw_transcript"] == "Could you open Sportify?"
        assert "Spotify" in u1["recognition"]["normalized_transcript"]
        assert u1["dialogue"]["mode"] == "short_ack"

        await asyncio.sleep(0.06)
        assert launched == ["Spotify"]

        # 3) Spotify verified open -> active music slot context ready
        st = coord.get_or_create_state("conv-e2e")
        assert st.slot_state.active_domain == "music"
        assert st.slot_state.slots.get("platform") == "Spotify"

        # 4) User follows up with phonetic split: "Yeah, play Alkaline Tree-O."
        u2 = await coord.handle_utterance(
            conversation_id="conv-e2e",
            raw_transcript="Yeah, play Alkaline Tree-O.",
            client_id="desk-1",
        )
        assert u2["keep_listening"] is True
        assert "Alkaline Trio" in u2["recognition"]["normalized_transcript"]
        assert "song" in u2["dialogue"]["display_text"].lower() or "track" in u2["dialogue"]["display_text"].lower()

        # 5) User adds duration constraint: "Play something longer than five minutes."
        u3 = await coord.handle_utterance(
            conversation_id="conv-e2e",
            raw_transcript="Play something longer than five minutes.",
            client_id="desk-1",
        )
        assert u3["task"] is not None
        assert u3["task"]["domain"] == "music"
        await asyncio.sleep(0.08)

        # Spotify must NOT be re-launched a second time!
        assert launched == ["Spotify"]
        assert "Radio" in u3["task"]["findings_summary"] or "Radio" in coord.get_or_create_state("conv-e2e").active_task().findings_summary

    asyncio.run(_run())


def test_phonetic_similarity_sanity() -> None:
    assert phonetic_similarity("sportify", "spotify") >= 0.88
    assert phonetic_similarity("spotifi", "spotify") >= 0.90
    assert phonetic_similarity("alkaline tree o", "alkaline trio") >= 0.85
    assert phonetic_similarity("crumb", "chrome") >= 0.72
    assert phonetic_similarity("banana", "spotify") < 0.45
