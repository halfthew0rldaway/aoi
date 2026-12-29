"""Comprehensive tests for Friday Natural Conversation & Human Response Behavior.

Covers:
1. Casual greetings & check-ins
2. Everyday conversations
3. Emotional & reflective conversations
4. Opinion requests (including topics mentioning 'internet' without triggering diagnostics)
5. Simple factual questions
6. Technical questions
7. Simple desktop commands
8. Multi-step commands
9. Successful tasks
10. Failed tasks
11. Partially completed tasks (Word unsaved, Spotify track found / not playing, Chrome open / search failed)
12. User interruption during speech
13. Casual conversation immediately after a desktop task
14. Desktop commands immediately after casual conversation
15. Natural spoken delivery (pronunciation, internal status stripping, no arbitrary cap on thoughtful chat)
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from conversation_coordinator import ConversationCoordinator, ConversationInterpreter, PlanStep, TaskPlan
from dialogue_policy import ProactiveDialoguePolicy, ResponseVariationManager
from friday_chat import (
    _build_system_prompt,
    build_human_conversation_directive,
    classify_human_interaction_mode,
)
from response_style import ResponseStylePolicy
from snapshot_store import SnapshotStore
from voice_policy import ResponseLengthPolicyEngine
from voice_resource_manager import ConversationSpeechComposer


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "natural_conv.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_intent_classification_distinguishes_casual_opinions_questions_tech_and_commands(tmp_path: Path) -> None:
    # 1. Casual greetings
    assert classify_human_interaction_mode("Hey Friday, how's it going?") == "casual_checkin"
    # 2. Everyday conversations
    assert classify_human_interaction_mode("You know what happened earlier?") == "casual_conversation"
    assert classify_human_interaction_mode("Let's talk about something.") == "casual_conversation"
    # 3. Emotional & reflective conversations
    assert classify_human_interaction_mode("I'm so tired today.") == "casual_conversation"
    assert classify_human_interaction_mode("Had a rough day at work.") == "casual_conversation"
    # 4. Opinion requests
    assert classify_human_interaction_mode("What do you think about this?") == "casual_conversation"
    assert classify_human_interaction_mode("What do you think about switching to fiber internet?") == "casual_conversation"
    # 5. Simple factual questions
    assert classify_human_interaction_mode("What is the capital of Japan?") == "simple_question"
    # 6. Technical questions
    assert classify_human_interaction_mode("Why is my network disconnecting?") == "technical_explanation"
    assert classify_human_interaction_mode("Explain how Rust borrow checking prevents data races.") == "technical_explanation"
    # 7. Simple desktop commands & multi-step commands
    assert classify_human_interaction_mode("Open Spotify.") == "command_or_task"
    assert classify_human_interaction_mode("Open Word and write this down.") == "command_or_task"
    assert classify_human_interaction_mode("Pause the music.") == "command_or_task"
    assert classify_human_interaction_mode("Check what's running.") == "command_or_task"

    # Prompt directive adapts tone without arbitrary word limits on casual conversation
    casual_dir = build_human_conversation_directive("I'm so tired today.", voice_mode=True)
    assert "CASUAL & THOUGHTFUL COMPANION" in casual_dir
    assert "Do NOT impose an artificial length limit" in casual_dir
    assert "Do NOT turn casual chat into a desktop task" in casual_dir

    cmd_dir = build_human_conversation_directive("Open Spotify.", voice_mode=True)
    assert "TASK EXECUTION" in cmd_dir
    assert "never hide failures" in cmd_dir.lower()

    # Full system prompt for casual greeting includes natural directive (not arbitrary word cap)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    prompt, meta = _build_system_prompt(
        store=store,
        last_user_message="Hey Friday, how's it going?",
        include_memory=False,
        include_pulse=False,
        include_graph=False,
        include_tasks=False,
        voice_mode=True,
    )
    assert meta["recall_mode"] == "progressive_casual"
    assert "CASUAL CHECK-IN" in prompt
    assert "under 24 words" not in prompt


def test_response_length_policy_allows_thoughtful_casual_conversation_without_chopping() -> None:
    thoughtful_reply = (
        "Long days like that really drain you, especially when it's a bunch of small things piling up. "
        "Honestly, if nothing is actually on fire tonight, stepping away from the screen for a bit helps more than trying to push through on fumes. "
        "Sometimes grabbing food, putting on something low-effort, and calling it a night is the smartest move. "
        "You can always look at the rest with fresh eyes tomorrow when it won't take twice as long."
    )
    shaped = ResponseLengthPolicyEngine.shape_for_speech(
        thoughtful_reply,
        user_text="I'm so tired today.",
    )
    assert shaped.category == "casual_conversation"
    assert shaped.truncated_for_speech is False
    assert "fresh eyes tomorrow" in shaped.spoken_text
    assert "Full details are on screen." not in shaped.spoken_text

    opinion_shaped = ResponseLengthPolicyEngine.shape_for_speech(
        thoughtful_reply,
        user_text="What do you think about this?",
    )
    assert opinion_shaped.category == "casual_conversation"
    assert opinion_shaped.truncated_for_speech is False


def test_natural_task_reporting_success_failure_partial_and_jargon_translation() -> None:
    # Jargon translation
    assert ResponseStylePolicy.sanitize_for_speech(
        "Task execution completed successfully. The requested application was initialized."
    ) == "Done."
    assert ResponseStylePolicy.sanitize_for_speech(
        "Playback verification returned a successful state."
    ) == "Yep, it's playing."
    assert ResponseStylePolicy.sanitize_for_speech(
        "An execution error occurred during the application interaction phase."
    ) == "I couldn't get that to work."

    # Successful tasks
    doc_ok = ResponseStylePolicy.format_document_result(action="save", doc_name="Notes.docx", ok=True)
    assert "Notes.docx" in doc_ok.spoken_text and "verified" not in doc_ok.spoken_text.lower()

    # Partial completion — Word opened but unsaved
    doc_partial = ResponseStylePolicy.format_document_result(
        action="save", doc_name="Notes.docx", ok=False, opened_only=True, unsaved=True
    )
    assert doc_partial.spoken_text == "Word's open, but I haven't saved the document yet."

    # Partial completion — Chrome opened, search failed
    chrome_partial = ResponseStylePolicy.format_browser_result(
        query="Taylor Swift", ok=False, opened_but_search_failed=True
    )
    assert chrome_partial.spoken_text == "Chrome opened, but the search didn't go through."

    # Failure — Chrome stopped responding (plain English, no raw stack trace)
    chrome_fail = ResponseStylePolicy.format_app_failed("Chrome", "step_timeout_after_15.0s")
    assert chrome_fail.spoken_text == "I couldn't get that to work. Chrome stopped responding."

    # Generic partial completion formatter
    gen_partial = ResponseStylePolicy.format_partial_completion(
        worked="Spotify found the track",
        missed="playback didn't start",
    )
    assert gen_partial.spoken_text == "Spotify found the track, but playback didn't start."


def test_personality_variation_avoids_back_to_back_repeats_and_corporate_filler() -> None:
    policy = ProactiveDialoguePolicy()
    mgr = policy.variation

    for fn in (
        lambda: policy.on_casual_checkin("conv-v"),
        lambda: policy.on_thanks("conv-v"),
        lambda: mgr.choose_task_ack("conv-v"),
        lambda: mgr.choose_completion("conv-v", verified=True),
        lambda: mgr.choose_failure("conv-v"),
        lambda: mgr.choose_interruption("conv-v"),
        lambda: mgr.choose_welcome_back("conv-v"),
        lambda: mgr.choose_clarification("conv-v"),
    ):
        first = fn()
        second = fn()
        assert first and second
        assert first != second, f"Repeated phrase back-to-back: {first!r}"
        assert "just let me know if you need anything else" not in first.lower()
        assert "just let me know if you need anything else" not in second.lower()


def test_coordinator_switches_cleanly_between_casual_conversation_and_desktop_tasks(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-switch"

        # A) Reflective / opinion casual chat does NOT create a fake desktop task or network diag!
        for casual_msg in (
            "I'm so tired today.",
            "What do you think about switching to fiber internet?",
            "You know what happened earlier?",
            "Let's talk about something.",
        ):
            res = await coord.handle_utterance(
                conversation_id=cid,
                raw_transcript=casual_msg,
                client_id="notch-1",
                surface="desktop_notch",
                client_capabilities=["desktop_local"],
            )
            assert res.get("delegate_to_chat") is True, f"Expected delegate_to_chat for {casual_msg!r}"
            assert res["task"] is None
            assert res["dispatch_to_client"] == []

        # B) Desktop command IMMEDIATELY after casual conversation executes cleanly!
        r_cmd = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Spotify.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_cmd["task"] is not None
        assert r_cmd["task"]["domain"] == "simple_action"
        assert r_cmd["dispatch_to_client"][0]["capability"] == "local.launch_app"
        assert r_cmd["dispatch_to_client"][0]["args"]["target"] == "Spotify"

        # Complete Spotify launch
        tid = r_cmd["task"]["task_id"]
        await coord.submit_observation(
            conversation_id=cid,
            task_id=tid,
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        # C) Casual conversation IMMEDIATELY after Spotify desktop task does NOT turn into a music search!
        r_post_casual = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="I'm so tired today.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_post_casual.get("delegate_to_chat") is True
        assert r_post_casual["dispatch_to_client"] == []

        # D) Gratitude gets a relaxed human reply without corporate boilerplate
        r_thanks = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Thanks!",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_thanks["dialogue"] is not None
        assert "anything else" not in r_thanks["dialogue"]["spoken_text"].lower()

        # E) Network diagnostic command STILL triggers network_diagnostics properly
        st = coord.get_or_create_state("conv-net")
        interp = ConversationInterpreter.interpret("Why is my internet dropping packets?", st)
        assert interp.turn_kind == "new_request"
        assert interp.domain == "network_diagnostics"

    asyncio.run(_run())


def test_spoken_delivery_composer_naturalizes_exe_shortcuts_and_strips_status_prefixes() -> None:
    c1 = ConversationSpeechComposer.compose("Status: verified. chrome.exe is open and Ctrl+L focuses the bar.")
    assert c1.speakable is True
    assert "Status:" not in c1.spoken_text
    assert ".exe" not in c1.spoken_text
    assert "Chrome" in c1.spoken_text
    assert "Control L" in c1.spoken_text

    c2 = ConversationSpeechComposer.compose("Step 1 of 3: Opening spotify.exe and checking wifi.")
    assert "Step 1 of 3" not in c2.spoken_text
    assert "Spotify" in c2.spoken_text
    assert "Wi-Fi" in c2.spoken_text
