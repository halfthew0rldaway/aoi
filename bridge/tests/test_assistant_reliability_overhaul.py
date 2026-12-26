"""End-to-end verification tests for FRIDAY Assistant Reliability & Experience Overhaul (Tests 1–8)."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from capability_registry import CAPABILITY_REGISTRY
from conversation_coordinator import ConversationCoordinator, PlanStep, TaskPlan
from deepgram_voice import get_voice_provider_status, resolve_deepgram_tts_voice
from language_policy import (
    build_voice_language_directive,
    extract_preserved_document_content,
    resolve_response_language,
)


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "reliability_overhaul.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_1_spotify_end_to_end_and_forbidden_browser_fallback(tmp_path: Path) -> None:
    """
    Test 1 — Spotify Workflow:
      - Open Spotify -> Play Alkaleri -> Pause -> Resume -> Skip.
      - Compound "Open Spotify and play Alkaleri" chains launch + resolve + native play.
      - Offline desktop NEVER silently falls back to a browser for Spotify!
    """
    coord = _make_coord(tmp_path)

    async def _fake_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        return {
            "ok": True,
            "summary": "Resolved Alkaleri on Spotify",
            "evidence": {
                "target_app": "Spotify",
                "app_id": "spotify",
                "uri": "spotify:track:1234567890abcdef",
                "adapter": "spotify_uri_direct",
                "direct_entity": True,
                "direct_match_title": "Alkaleri",
                "query": "Alkaleri",
            },
        }

    coord.register_executor("bridge.media.resolve_uri", _fake_resolve)

    async def _run() -> None:
        # 1a. Offline desktop -> MUST block honestly instead of opening browser
        r_off = await coord.handle_utterance(
            conversation_id="conv-t1-offline",
            raw_transcript="Play Alkaleri on Spotify.",
            client_id="web-only",
            surface="aoi_web",
            client_capabilities=[],
        )
        assert r_off["task"] is None
        assert "browser" in r_off["dialogue"]["display_text"].lower() or "desktop" in r_off["dialogue"]["display_text"].lower()

        # 1b. Full Spotify chain on connected desktop
        r1 = await coord.handle_utterance(
            conversation_id="conv-t1",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
            registered_protocols=["spotify:"],
        )
        await coord.submit_observation(
            conversation_id="conv-t1",
            task_id=r1["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        r2 = await coord.handle_utterance(
            conversation_id="conv-t1",
            raw_transcript="Play Alkaleri.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r2["task"]["target_app"] == "Spotify"
        await asyncio.sleep(0.05)
        snap = coord.get_active_snapshot("conv-t1")
        play_step = next(s for s in snap["active_task"]["steps"] if s["step_id"] == "s-media-play")
        assert play_step["capability"] == "local.app.play_media"
        assert play_step["args"]["uri"].startswith("spotify:")

        await coord.submit_observation(
            conversation_id="conv-t1",
            task_id=r2["task"]["task_id"],
            step_id="s-media-play",
            observation={
                "ok": True,
                "summary": "Playing Alkaleri on Spotify.",
                "evidence": {"target_app": "Spotify", "opened_in_app": True, "playback_confirmed": True, "direct_match_title": "Alkaleri"},
            },
        )

        for utterance, expected_action in (("Pause.", "pause"), ("Resume.", "resume"), ("Skip.", "next")):
            rm = await coord.handle_utterance(
                conversation_id="conv-t1",
                raw_transcript=utterance,
                client_id="desk-1",
                client_capabilities=["desktop_local"],
            )
            assert rm["task"]["domain"] == "media_control"
            assert rm["task"]["target_app"] == "Spotify"
            assert rm["task"]["steps"][0]["args"]["media_action"] == expected_action
            await coord.submit_observation(
                conversation_id="conv-t1",
                task_id=rm["task"]["task_id"],
                step_id=rm["task"]["steps"][0]["step_id"],
                observation={"ok": True, "summary": f"{expected_action} ok", "evidence": {"verified": True}},
            )

        # 1c. Compound "Open Spotify and play Alkaleri"
        r_comp = await coord.handle_utterance(
            conversation_id="conv-t1-comp",
            raw_transcript="Open Spotify and play Alkaleri.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        step_ids = [s["step_id"] for s in r_comp["task"]["steps"]]
        assert "s-launch-app" in step_ids
        assert "s-media-resolve" in step_ids
        assert "s-media-play" in step_ids

    asyncio.run(_run())


def test_2_microsoft_word_write_save_and_clarification_without_restart(tmp_path: Path) -> None:
    """
    Test 2 — Microsoft Word Workflow:
      - Open Microsoft Word -> Write A B C D E F G -> Save the document.
      - Clarification without restarting: "Open Word and write the report" -> asks what to include ->
        user supplies content -> writes directly into Word!
      - Modal dialog error -> actionable plain-English recovery guidance.
    """
    coord = _make_coord(tmp_path)

    async def _run() -> None:
        r1 = await coord.handle_utterance(
            conversation_id="conv-t2",
            raw_transcript="Open Microsoft Word.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r1["dispatch_to_client"][0]["capability"] == "local.launch_app"
        await coord.submit_observation(
            conversation_id="conv-t2",
            task_id=r1["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Microsoft Word is open.", "evidence": {"app": "Microsoft Word", "launched": True}},
        )

        # Follow-up write without repeating "Word"
        r2 = await coord.handle_utterance(
            conversation_id="conv-t2",
            raw_transcript="Write A B C D E F G.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r2["task"]["domain"] == "document"
        assert r2["task"]["target_app"] == "Microsoft Word"
        write_step = next(s for s in r2["task"]["steps"] if s["capability"] == "local.word.write_text")
        assert write_step["args"]["text"] == "A B C D E F G"

        await coord.submit_observation(
            conversation_id="conv-t2",
            task_id=r2["task"]["task_id"],
            step_id=write_step["step_id"],
            observation={
                "ok": True,
                "summary": "Verified text written to Document1.",
                "evidence": {"adapter": "word_com", "verified": True, "doc_name": "Document1", "char_count": 13},
            },
        )
        snap_w = coord.get_active_snapshot("conv-t2")
        assert snap_w["active_task"]["status"] == "verified"
        assert "Document1" in snap_w["active_task"]["findings_summary"]

        # Save the document
        r3 = await coord.handle_utterance(
            conversation_id="conv-t2",
            raw_transcript="Save the document as Alphabet Notes.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        save_step = next(s for s in r3["task"]["steps"] if s["capability"] == "local.word.save_doc")
        assert "Alphabet Notes" in str(save_step["args"].get("file_name", ""))
        await coord.submit_observation(
            conversation_id="conv-t2",
            task_id=r3["task"]["task_id"],
            step_id=save_step["step_id"],
            observation={
                "ok": True,
                "summary": "Saved Alphabet Notes.docx",
                "evidence": {"adapter": "word_com", "verified": True, "doc_name": "Alphabet Notes.docx", "doc_path": "C:\\Users\\bleu\\Documents\\Alphabet Notes.docx", "saved": True},
            },
        )
        assert "Alphabet Notes.docx" in coord.get_active_snapshot("conv-t2")["active_task"]["findings_summary"]

        # Clarification without restarting
        r_clar = await coord.handle_utterance(
            conversation_id="conv-t2-clar",
            raw_transcript="Open Word and write the report.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_clar["pending_question"] is not None
        assert "contain" in r_clar["dialogue"]["display_text"].lower() or "write" in r_clar["dialogue"]["display_text"].lower()

        r_ans = await coord.handle_utterance(
            conversation_id="conv-t2-clar",
            raw_transcript="Quarterly revenue grew 18 percent across all regions.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_ans["task"]["domain"] == "document"
        w_step = next(s for s in r_ans["task"]["steps"] if s["capability"] == "local.word.write_text")
        assert "Quarterly revenue grew 18 percent" in w_step["args"]["text"]

        # Modal dialog failure produces actionable guidance
        await coord.submit_observation(
            conversation_id="conv-t2-clar",
            task_id=r_ans["task"]["task_id"],
            step_id=w_step["step_id"],
            observation={"ok": False, "error": "Word is busy with an open dialog (RPC_E_CALL_REJECTED)."},
        )
        snap_err = coord.get_active_snapshot("conv-t2-clar")
        assert snap_err["active_task"]["status"] == "failed"
        assert "dialog" in snap_err["active_task"]["findings_summary"].lower()

    asyncio.run(_run())


def test_3_chrome_search_open_first_summarize_and_save_to_word(tmp_path: Path) -> None:
    """
    Test 3 — Chrome -> Search -> Open First Result -> Summarize -> Save Summary to Word.
    """
    coord = _make_coord(tmp_path)

    async def _run() -> None:
        r_open = await coord.handle_utterance(
            conversation_id="conv-t3",
            raw_transcript="Open Chrome.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        await coord.submit_observation(
            conversation_id="conv-t3",
            task_id=r_open["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Google Chrome is open.", "evidence": {"app": "Google Chrome", "launched": True}},
        )

        # Search for React documentation
        r_search = await coord.handle_utterance(
            conversation_id="conv-t3",
            raw_transcript="Search for React documentation.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_search["task"]["domain"] == "browser"
        assert r_search["task"]["target_app"] == "Google Chrome"
        await asyncio.sleep(0.06)
        await coord.submit_observation(
            conversation_id="conv-t3",
            task_id=r_search["task"]["task_id"],
            step_id="s-search-web",
            observation={"ok": True, "summary": "Opened search in Chrome.", "evidence": {"opened_in_app": True}},
        )

        # Open the first result
        r_first = await coord.handle_utterance(
            conversation_id="conv-t3",
            raw_transcript="Open the first result.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_first["task"]["domain"] == "browser"
        open_step = r_first["dispatch_to_client"][0]
        assert open_step["capability"] == "local.open_url"
        assert "react.dev" in open_step["args"]["url"]
        await coord.submit_observation(
            conversation_id="conv-t3",
            task_id=r_first["task"]["task_id"],
            step_id=open_step["step_id"],
            observation={"ok": True, "summary": "Opened React Documentation.", "evidence": {"opened_in_app": True}},
        )

        # Summarize this page
        r_sum = await coord.handle_utterance(
            conversation_id="conv-t3",
            raw_transcript="Summarize this page.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_sum["task"]["domain"] == "browser"
        await asyncio.sleep(0.06)
        snap_sum = coord.get_active_snapshot("conv-t3")
        assert snap_sum["active_task"]["status"] == "verified"
        assert "react" in snap_sum["active_task"]["findings_summary"].lower()

        # Save the summary to a document (chains Chrome summary -> Microsoft Word!)
        r_save_doc = await coord.handle_utterance(
            conversation_id="conv-t3",
            raw_transcript="Save the summary to a document.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_save_doc["task"]["domain"] == "document"
        assert r_save_doc["task"]["target_app"] == "Microsoft Word"
        write_step = next(s for s in r_save_doc["task"]["steps"] if s["capability"] == "local.word.write_text")
        assert "react" in write_step["args"]["text"].lower()

    asyncio.run(_run())


def test_4_multi_app_concurrent_chrome_and_spotify_without_context_clobbering(tmp_path: Path) -> None:
    """
    Test 4 — Multi-App Workflow:
      Open Chrome + Open Spotify + Play Alkaleri + Search for Laravel documentation in Chrome +
      What was the Laravel documentation about? -> both contexts stay isolated & accurate.
    """
    coord = _make_coord(tmp_path)

    async def _fast_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        return {
            "ok": True,
            "summary": "Resolved Alkaleri",
            "evidence": {"target_app": "Spotify", "uri": "spotify:search:Alkaleri", "direct_match_title": "Alkaleri"},
        }

    coord.register_executor("bridge.media.resolve_uri", _fast_resolve)

    async def _run() -> None:
        r_ch = await coord.handle_utterance(
            conversation_id="conv-t4",
            raw_transcript="Open Chrome.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        await coord.submit_observation(
            conversation_id="conv-t4",
            task_id=r_ch["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Chrome is open.", "evidence": {"app": "Google Chrome", "launched": True}},
        )

        r_sp = await coord.handle_utterance(
            conversation_id="conv-t4",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        await coord.submit_observation(
            conversation_id="conv-t4",
            task_id=r_sp["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        # Play Alkaleri -> Spotify
        r_play = await coord.handle_utterance(
            conversation_id="conv-t4",
            raw_transcript="Play Alkaleri.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_play["task"]["target_app"] == "Spotify"

        # Search for Laravel documentation in Chrome -> Chrome (does NOT cancel Spotify!)
        r_lar = await coord.handle_utterance(
            conversation_id="conv-t4",
            raw_transcript="Search for Laravel documentation in Chrome.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_lar["task"]["target_app"] == "Google Chrome"
        await asyncio.sleep(0.06)

        # Follow-up question about Laravel docs uses browser WorkflowContext
        r_about = await coord.handle_utterance(
            conversation_id="conv-t4",
            raw_transcript="What was the Laravel documentation about?",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_about["task"]["domain"] == "browser"
        await asyncio.sleep(0.06)
        snap = coord.get_active_snapshot("conv-t4")
        assert "laravel" in snap["active_task"]["findings_summary"].lower()

    asyncio.run(_run())


def test_5_turn_recorded_sync_events_and_no_vague_aoi_label(tmp_path: Path) -> None:
    """
    Test 5 — Web <-> Notch turn sync emits `conversation.turn_recorded` with unique turn_id,
    and general fallback steps NEVER use the vague 'Analyze request with AOI' label.
    """
    coord = _make_coord(tmp_path)
    sub_id, _backlog, q = coord.subscribe(conversation_id="conv-t5")

    async def _run() -> None:
        r = await coord.handle_utterance(
            conversation_id="conv-t5",
            raw_transcript="Compare Rust and Go for backend microservices.",
            client_id="desk-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        if r["task"]:
            for s in r["task"]["steps"]:
                assert "Analyze request with AOI" not in s["title"]
        events: list[dict[str, Any]] = []
        while not q.empty():
            events.append(q.get_nowait().to_dict())
        turn_events = [e for e in events if e.get("event_type") == "conversation.turn_recorded"]
        assert len(turn_events) >= 1
        assert turn_events[0]["payload"]["role"] == "user"
        assert turn_events[0]["payload"]["turn_id"] == r["turn_id"]

    try:
        asyncio.run(_run())
    finally:
        coord.unsubscribe(sub_id)


def test_6_language_consistency_and_honest_voice_accent(tmp_path: Path) -> None:
    """
    Test 6 — Language Consistency & Voice Honesty:
      - `Write "Selamat pagi" in Word` preserves exact Indonesian content while Friday replies in English.
      - Explicit override switches cleanly (`Reply in Indonesian` -> `id`, `Speak in English` -> `en`).
      - Deepgram `Jess` is honestly reported as `en-US` (American), with verified `en-GB` alternatives
        `Pandora` (`aura-2-pandora-en`) and `Draco` (`aura-2-draco-en`) exposed without silently swapping Jess.
    """
    # Quoted Indonesian document content -> response stays English!
    res = resolve_response_language('Write "Selamat pagi" in Word')
    assert res == "en"
    assert extract_preserved_document_content('Write "Selamat pagi" in Word') == "Selamat pagi"
    assert "English" in build_voice_language_directive(res)

    # Explicit overrides
    res_id = resolve_response_language("Reply in Indonesian from now on")
    assert res_id == "id"
    res_en = resolve_response_language("Switch back to English", conversation_override="id")
    assert res_en == "en"

    # End-to-end Word command with Indonesian text -> English confirmation!
    coord = _make_coord(tmp_path)

    async def _run() -> None:
        r = await coord.handle_utterance(
            conversation_id="conv-t6",
            raw_transcript='Write "Selamat pagi" in Word.',
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        w_step = next(s for s in r["task"]["steps"] if s["capability"] == "local.word.write_text")
        assert w_step["args"]["text"] == "Selamat pagi"
        await coord.submit_observation(
            conversation_id="conv-t6",
            task_id=r["task"]["task_id"],
            step_id=w_step["step_id"],
            observation={
                "ok": True,
                "summary": "Verified text written.",
                "evidence": {"adapter": "word_com", "verified": True, "doc_name": "Document1"},
            },
        )
        summary = coord.get_active_snapshot("conv-t6")["active_task"]["findings_summary"]
        assert summary.startswith("Done.")
        assert "Microsoft Word" in summary

    asyncio.run(_run())

    # Honest voice accent metadata (Jess = en-US American, Pandora/Draco = en-GB British)
    status = get_voice_provider_status()
    jess = resolve_deepgram_tts_voice("jess")
    pandora = resolve_deepgram_tts_voice("pandora")
    draco = resolve_deepgram_tts_voice("draco")
    assert jess["language"] == "en-US"
    assert "American" in jess["accent"]
    assert pandora["model"] == "aura-2-pandora-en"
    assert pandora["language"] == "en-GB"
    assert pandora["endpoint"] == "/v1/speak"
    assert draco["model"] == "aura-2-draco-en"
    assert draco["language"] == "en-GB"
    assert status["supported_british_alternatives"]
    assert any(v["model"] == "aura-2-pandora-en" for v in status["supported_british_alternatives"])


def test_7_capability_registry_honesty_and_deterministic_selection() -> None:
    """
    Test 7 — Centralized Capability Registry selects real adapters deterministically
    and reports honest limitations without fake claims or premature refusals.
    """
    # Word write -> Word COM adapter
    w_strat = CAPABILITY_REGISTRY.select_execution_strategy(
        operation="write_text",
        target_app="Microsoft Word",
        client_capabilities=["desktop_local"],
    )
    assert w_strat.available is True
    assert w_strat.selected is not None
    assert w_strat.selected.capability_id == "local.word.write_text"

    # Spotify play -> native protocol URI (never browser)
    sp_strat = CAPABILITY_REGISTRY.select_execution_strategy(
        operation="play_media",
        target_app="Spotify",
        client_capabilities=["desktop_local"],
        registered_protocols=["spotify:"],
    )
    assert sp_strat.available is True
    assert sp_strat.selected is not None
    assert "spotify" in sp_strat.selected.capability_id

    # Spotify play without desktop client -> honestly blocked, never browser!
    sp_off = CAPABILITY_REGISTRY.select_execution_strategy(
        operation="play_media",
        target_app="Spotify",
        client_capabilities=["aoi_web"],
    )
    assert sp_off.available is False
    assert sp_off.precedence_tier == "desktop_unavailable"

    # Unsupported operation -> honest limitation
    unk = CAPABILITY_REGISTRY.select_execution_strategy(
        operation="edit_video_timeline",
        target_app="Premiere Pro",
        client_capabilities=["desktop_local"],
    )
    assert unk.available is False
    assert unk.precedence_tier == "limitation"
    assert unk.limitation_explanation
