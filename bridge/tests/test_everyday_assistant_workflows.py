"""End-to-end automated integration tests for Friday Everyday Assistant Scenarios A-H.

Tests real ConversationCoordinator + SecondBrainStore + ReminderService +
AppContext + DialoguePolicy + DesktopExecution against ephemeral SQLite
databases (zero mocks for core state, memory, notes, reminders, or routing).
"""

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

from app_context import (
    ApplicationContext,
    ContextualTargetResolver,
    EntityContext,
    WorkflowContext,
    evaluate_quick_calculation,
)
from brain_notes import SecondBrainStore
from conversation_coordinator import ConversationCoordinator
from desktop_execution import parse_window_or_monitor_command
from dialogue_policy import ProactiveDialoguePolicy, ResponseVariationManager
from reminder_service import ReminderService


def _make_runtime(tmp_path: Path) -> tuple[
    ConversationCoordinator,
    SecondBrainStore,
    ReminderService,
]:
    db_path = tmp_path / "everyday_ops.db"
    lock = threading.RLock()

    def connect_fn() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    second_brain = SecondBrainStore(workspace_dir=tmp_path, auto_init=True)
    reminder_service = ReminderService(connect_fn=connect_fn, lock=lock, auto_init=True)

    coord = ConversationCoordinator(
        connect_fn=connect_fn,
        db_lock=lock,
        second_brain=second_brain,
        reminder_service=reminder_service,
    )
    return coord, second_brain, reminder_service


def _win_payload(conv_id: str, text: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "conversation_id": conv_id,
        "raw_transcript": text,
        "client_id": "desktop-notch-test",
        "surface": "desktop_notch",
        "client_capabilities": ["desktop_local"],
        "origin_device_id": "win-desktop-primary",
        "registered_protocols": ["spotify:"],
    }
    payload.update(extra)
    return payload


async def _complete_pending_client_steps(coord: ConversationCoordinator, conv_id: str) -> list[dict[str, Any]]:
    """Simulate the desktop client returning native OS evidence for awaiting_client steps."""
    completed: list[dict[str, Any]] = []
    for _ in range(4):
        await asyncio.sleep(0.03)
        snap = coord.get_active_snapshot(conv_id)
        found_any = False
        for t in snap.get("active_tasks") or []:
            for step in t.get("steps") or []:
                if step.get("status") != "awaiting_client":
                    continue
                found_any = True
                cap = step.get("capability")
                args = step.get("args") or {}
                if cap == "local.launch_app":
                    app_name = args.get("target") or t.get("target_app") or "App"
                    obs = {
                        "ok": True,
                        "summary": f"{app_name} is open.",
                        "evidence": {"app": app_name, "launched": True, "verified": True},
                    }
                elif cap in {"local.spotify.play", "local.app.play_media"}:
                    q = args.get("query") or "music"
                    obs = {
                        "ok": True,
                        "summary": f"Playing {q} on Spotify.",
                        "evidence": {
                            "target_app": "Spotify",
                            "opened_in_app": True,
                            "playback_confirmed": True,
                            "playback_verified": True,
                            "track_title": f"Top Track ({q})",
                            "artist": q,
                            "verified": True,
                        },
                    }
                elif cap == "local.word.write_text":
                    txt = args.get("text") or ""
                    obs = {
                        "ok": True,
                        "summary": "Typed text into Word.",
                        "evidence": {
                            "adapter": "word_com",
                            "doc_name": "Document1",
                            "inserted_text": txt,
                            "saved": False,
                            "verified": True,
                        },
                    }
                elif cap == "local.word.save_doc":
                    fn = args.get("file_name") or "project notes"
                    obs = {
                        "ok": True,
                        "summary": f"Saved as {fn}.docx.",
                        "evidence": {
                            "adapter": "word_com",
                            "saved": True,
                            "doc_name": f"{fn}.docx",
                            "document_path": f"C:\\Users\\bleu\\Documents\\{fn}.docx",
                            "verified": True,
                        },
                    }
                elif cap in {"local.browser.open_url", "local.open_url"}:
                    url = args.get("url") or "https://react.dev"
                    obs = {
                        "ok": True,
                        "summary": f"Opened {url}.",
                        "evidence": {"target_app": "Google Chrome", "url": url, "verified": True},
                    }
                elif cap == "local.browser.go_back":
                    obs = {
                        "ok": True,
                        "summary": "Went back in Chrome.",
                        "evidence": {"target_app": "Google Chrome", "verified": True},
                    }
                else:
                    obs = {"ok": True, "summary": "Done.", "evidence": {"verified": True}}
                res = await coord.submit_observation(
                    conversation_id=conv_id,
                    task_id=t["task_id"],
                    step_id=step["step_id"],
                    observation=obs,
                )
                completed.append({"capability": cap, "args": args, "response": res})
        if not found_any:
            break
    return completed


def test_scenario_a_starting_the_day_music_mood_and_switch_to_chrome(tmp_path: Path) -> None:
    """Scenario A: Greeting -> Open Spotify -> Play something from The 1975 -> Something more upbeat -> Actually, open Chrome."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-a"

    # Verify parsing cleans "something from" cleanly
    app_ctx = ApplicationContext()
    app_ctx.record_launched("Spotify")
    resolved = ContextualTargetResolver.interpret(
        "Play something from The 1975",
        app_context=app_ctx,
        entity_context=EntityContext(),
        workflow_context=WorkflowContext(),
    )
    assert resolved.intent == "media_play"
    assert resolved.entity and "1975" in resolved.entity.lower()
    assert "something from" not in (resolved.entity or "").lower()

    async def _run() -> None:
        # 1. Morning greeting — natural, no unnecessary desktop task
        r1 = await coord.handle_utterance(**_win_payload(conv_id, "Hey Friday, morning."))
        assert r1["ok"] is True
        assert r1["dialogue"]["display_text"]
        assert r1["task"] is None

        # 2. Open Spotify
        r2 = await coord.handle_utterance(**_win_payload(conv_id, "Open Spotify."))
        assert r2["task"] is not None
        assert r2["task"]["target_app"] == "Spotify"
        await _complete_pending_client_steps(coord, conv_id)

        # 3. Play something from The 1975 -> stays native in Spotify (zero browser fallback!)
        r3 = await coord.handle_utterance(**_win_payload(conv_id, "Play something from The 1975."))
        assert r3["task"] is not None
        assert r3["task"]["target_app"] == "Spotify"
        step_caps = [s["capability"] for s in r3["task"]["steps"]]
        assert "local.spotify.play" in step_caps
        assert "local.browser.open_url" not in step_caps
        play_step = next(s for s in r3["task"]["steps"] if s["capability"] == "local.spotify.play")
        assert "1975" in str(play_step["args"].get("query", "")).lower()
        await _complete_pending_client_steps(coord, conv_id)

        # 4. "Something more upbeat." -> refines mood inside Spotify (zero browser fallback!)
        r4 = await coord.handle_utterance(**_win_payload(conv_id, "Something more upbeat."))
        assert r4["task"] is not None
        assert r4["task"]["target_app"] == "Spotify"
        upbeat_step = next(s for s in r4["task"]["steps"] if s["capability"] == "local.spotify.play")
        assert "upbeat" in str(upbeat_step["args"].get("query", "")).lower()
        await _complete_pending_client_steps(coord, conv_id)

        # 5. "Actually, open Chrome." -> cleanly switches target app to Google Chrome
        r5 = await coord.handle_utterance(**_win_payload(conv_id, "Actually, open Chrome."))
        assert r5["task"] is not None
        assert r5["task"]["target_app"] == "Google Chrome"

    asyncio.run(_run())


def test_scenario_b_quick_productivity_word_write_down_and_save_as(tmp_path: Path) -> None:
    """Scenario B: Open Word -> Write down that I need to finish the report tomorrow -> Save it as project notes."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-b"

    # Verify "write down that ..." strips filler cleanly
    w_app_ctx = ApplicationContext()
    w_app_ctx.record_launched("Word")
    w_interp = ContextualTargetResolver.interpret(
        "Write down that I need to finish the report tomorrow.",
        app_context=w_app_ctx,
        entity_context=EntityContext(),
        workflow_context=WorkflowContext(),
    )
    assert w_interp.intent == "document_write"
    assert w_interp.entity == "I need to finish the report tomorrow"

    async def _run() -> None:
        r1 = await coord.handle_utterance(**_win_payload(conv_id, "Open Word."))
        assert "word" in str(r1["task"]["target_app"]).lower()
        await _complete_pending_client_steps(coord, conv_id)

        r2 = await coord.handle_utterance(
            **_win_payload(conv_id, "Write down that I need to finish the report tomorrow.")
        )
        assert "word" in str(r2["task"]["target_app"]).lower()
        write_step = next(s for s in r2["task"]["steps"] if s["capability"] == "local.word.write_text")
        assert write_step["args"]["text"] == "I need to finish the report tomorrow"
        await _complete_pending_client_steps(coord, conv_id)

        r3 = await coord.handle_utterance(**_win_payload(conv_id, "Save it as project notes."))
        assert "word" in str(r3["task"]["target_app"]).lower()
        save_step = next(s for s in r3["task"]["steps"] if s["capability"] == "local.word.save_doc")
        assert "project notes" in str(save_step["args"].get("file_name", "")).lower()
        await _complete_pending_client_steps(coord, conv_id)

    asyncio.run(_run())


def test_scenario_c_casual_conversation_interrupt_and_topic_switch(tmp_path: Path) -> None:
    """Scenario C: Casual check-in -> Interrupt -> Switch cleanly to desktop command."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-c"

    async def _run() -> None:
        r1 = await coord.handle_utterance(**_win_payload(conv_id, "Hey Friday, how's it going?"))
        assert r1["task"] is None
        assert r1["dialogue"]["display_text"]

        # User interrupts speech mid-way (does NOT destroy conversation)
        intr = coord.notify_interrupt(
            conversation_id=conv_id,
            client_id="desktop-notch-test",
            surface="desktop_notch",
            reason="user_barge_in",
            cancel_task=False,
        )
        assert intr["ok"] is True

        # Follow-up topic switch into desktop action executes immediately
        r2 = await coord.handle_utterance(**_win_payload(conv_id, "Actually, open Spotify."))
        assert r2["task"] is not None
        assert r2["task"]["target_app"] == "Spotify"

    asyncio.run(_run())


def test_scenario_d_browser_search_second_result_and_go_back(tmp_path: Path) -> None:
    """Scenario D: Search React documentation -> Open the second result -> Go back (browser history, NOT Spotify!)."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-d"

    async def _run() -> None:
        r1 = await coord.handle_utterance(
            **_win_payload(conv_id, "Open Chrome and search for React documentation.")
        )
        assert r1["task"] is not None
        assert r1["task"]["target_app"] == "Google Chrome"
        await _complete_pending_client_steps(coord, conv_id)

        # Confirm Coordinator stored ranked search results & browser history
        state = coord.get_or_create_state(conv_id)
        assert len(state.workflow_context.browser_search_results) >= 2
        second_url = state.workflow_context.browser_search_results[1]["url"]

        # "Open the second result." -> opens exact 2nd result URL in Chrome
        r2 = await coord.handle_utterance(**_win_payload(conv_id, "Open the second result."))
        assert r2["task"] is not None
        assert r2["task"]["target_app"] == "Google Chrome"
        open_step = next(s for s in r2["task"]["steps"] if s["capability"] in {"local.open_url", "local.browser.open_url"})
        assert open_step["args"]["url"] == second_url
        await _complete_pending_client_steps(coord, conv_id)

        # "Go back." -> routes to browser_go_back (NOT Spotify previous track!)
        back_interp = ContextualTargetResolver.interpret(
            "Go back.",
            app_context=state.app_context,
            entity_context=state.entity_context,
            workflow_context=state.workflow_context,
        )
        assert back_interp.intent == "browser_go_back"
        r3 = await coord.handle_utterance(**_win_payload(conv_id, "Go back."))
        assert r3["task"] is not None
        assert r3["task"]["target_app"] == "Google Chrome"
        back_step = next(s for s in r3["task"]["steps"] if s["capability"] == "local.browser.go_back")
        assert back_step is not None
        await _complete_pending_client_steps(coord, conv_id)

    asyncio.run(_run())


def test_scenario_e_cancel_never_mind_and_resumable_task_lifecycle(tmp_path: Path) -> None:
    """Scenario E: Cancel mid-task, 'Never mind' when idle, and truthful task_lifecycle + resumable fields."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-e"

    async def _run() -> None:
        # Idle "Never mind" returns a natural varied acknowledgement instead of error
        r_idle = await coord.handle_utterance(**_win_payload(conv_id, "Never mind."))
        assert r_idle["ok"] is True
        assert r_idle["task"] is None
        assert r_idle["dialogue"]["display_text"]

        # Start a task and verify structured task_lifecycle metadata
        r1 = await coord.handle_utterance(**_win_payload(conv_id, "Open Spotify."))
        task = r1["task"]
        assert task["task_lifecycle"] in {"IN_PROGRESS", "WAITING_FOR_APPLICATION", "WAITING_FOR_RESPONSE"}
        assert "resumable" in task
        assert "waiting_reason" in task

        # Cancel while in progress
        r_stop = await coord.handle_utterance(**_win_payload(conv_id, "Stop."))
        assert r_stop["ok"] is True
        snap = coord.get_active_snapshot(conv_id)
        assert len(snap["active_tasks"]) == 0

        # New command right after cancellation runs cleanly with zero stale state interference
        r_next = await coord.handle_utterance(**_win_payload(conv_id, "Open Word."))
        assert "word" in str(r_next["task"]["target_app"]).lower()
        assert r_next["task"]["status"] != "cancelled"

    asyncio.run(_run())


def test_scenario_f_notes_dedup_reminder_ambiguity_and_memory_recall(tmp_path: Path) -> None:
    """Scenario F: Quick note with dedup, note search, ambiguous vs explicit reminder, and memory recall."""
    coord, second_brain, reminder_service = _make_runtime(tmp_path)
    conv_id = "scenario-f"

    async def _run() -> None:
        # 1. Capture note -> persisted in canonical SecondBrainStore
        r1 = await coord.handle_utterance(
            **_win_payload(conv_id, "Take a note that the project deadline moved to Friday.")
        )
        assert r1["ok"] is True
        assert "saved" in r1["dialogue"]["display_text"].lower() or "noted" in r1["dialogue"]["display_text"].lower()

        # 2. Exact duplicate note is deduplicated cleanly (no duplicate rows!)
        r1_dup = await coord.handle_utterance(
            **_win_payload(conv_id, "Take a note that the project deadline moved to Friday.")
        )
        assert r1_dup["ok"] is True
        assert "already" in r1_dup["dialogue"]["display_text"].lower()

        # 3. Search note -> MUST NOT hijack into web search or Spotify!
        r2 = await coord.handle_utterance(**_win_payload(conv_id, "Find the note about the project."))
        assert r2["ok"] is True
        assert r2["task"] is None
        assert "deadline" in r2["dialogue"]["display_text"].lower() or "project" in r2["dialogue"]["display_text"].lower()

        # 4. Ambiguous reminder ("next week") -> asks for exact day/time instead of guessing silently!
        r3 = await coord.handle_utterance(
            **_win_payload(conv_id, "Remind me next week to review the architecture doc.")
        )
        assert r3["ok"] is True
        assert "?" in r3["dialogue"]["display_text"]
        assert coord.get_or_create_state(conv_id).pending_question is not None

        # 5. User clarifies exact time -> saves into canonical ReminderService!
        r4 = await coord.handle_utterance(**_win_payload(conv_id, "Tomorrow at 9am"))
        assert r4["ok"] is True
        assert coord.get_or_create_state(conv_id).pending_question is None
        reminders_res = reminder_service.list_reminders()
        reminders = reminders_res.get("items", []) if isinstance(reminders_res, dict) else list(reminders_res)
        assert len(reminders) >= 1
        assert any("architecture" in str(item.get("title", "")).lower() for item in reminders)

        # 6. Memory recall queries canonical notes + reminders honestly
        r5 = await coord.handle_utterance(**_win_payload(conv_id, "What did I save about the project?"))
        assert r5["ok"] is True
        assert "deadline" in r5["dialogue"]["display_text"].lower() or "project" in r5["dialogue"]["display_text"].lower()

    asyncio.run(_run())


def test_scenario_g_quick_calculations_and_window_controls(tmp_path: Path) -> None:
    """Scenario G: Safe zero-eval calculations, unit conversions, and everyday window controls."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-g"

    # Quick calc & conversions (AST-safe, zero eval)
    c1 = evaluate_quick_calculation("What's 15% of 240?")
    assert c1 and "36" in c1[1]
    c2 = evaluate_quick_calculation("Convert 10 km to miles")
    assert c2 and "6.21" in c2[1]
    c3 = evaluate_quick_calculation("100 C to F")
    assert c3 and "212" in c3[1]

    async def _run() -> None:
        # Through Coordinator: instant answer with zero desktop task
        r1 = await coord.handle_utterance(**_win_payload(conv_id, "What's 15% of 240?"))
        assert r1["ok"] is True
        assert r1["task"] is None
        assert "36" in r1["dialogue"]["display_text"]

    asyncio.run(_run())

    # Window control parser supports shrink, enlarge, close, and keeps monitor affinity on bare snap
    assert parse_window_or_monitor_command("Make it smaller", active_app="Chrome").action == "shrink"
    assert parse_window_or_monitor_command("Make it bigger", active_app="Chrome").action == "enlarge"
    assert parse_window_or_monitor_command("Close it", active_app="Chrome").action == "close"
    snap_cmd = parse_window_or_monitor_command("Snap it left", active_app="Chrome")
    assert snap_cmd.action == "snap"
    assert snap_cmd.target_monitor == ""  # stay on window's current monitor!


def test_scenario_h_cross_surface_shared_state_and_personality_variation(tmp_path: Path) -> None:
    """Scenario H: Desktop + Web share one ConversationCoordinator state, and responses vary naturally."""
    coord, _, _ = _make_runtime(tmp_path)
    conv_id = "scenario-h-shared"

    async def _run() -> None:
        # Desktop starts Spotify task
        r_desk = await coord.handle_utterance(**_win_payload(conv_id, "Open Spotify."))
        task_id = r_desk["task"]["task_id"]

        # Web reads same canonical snapshot -> sees exact same active task & target_app
        snap = coord.get_active_snapshot(conv_id)
        assert snap["active_task_id"] == task_id
        assert snap["active_task"]["target_app"] == "Spotify"

        # Web submits follow-up in same conversation -> inherits Desktop context seamlessly
        await _complete_pending_client_steps(coord, conv_id)
        r_web = await coord.handle_utterance(
            conversation_id=conv_id,
            raw_transcript="Play Red by Taylor Swift.",
            client_id="aoi-web-test",
            surface="aoi_web",
            client_capabilities=["desktop_local"],
        )
        assert r_web["ok"] is True
        assert r_web["task"]["target_app"] == "Spotify"

    asyncio.run(_run())

    # Personality variation manager avoids immediate repetition across greetings, acks, and completions
    var = ResponseVariationManager()
    policy = ProactiveDialoguePolicy(variation=var)
    morning_greetings = {
        policy.on_casual_checkin(conv_id, text_hint="Good morning!", hour=8) for _ in range(4)
    }
    assert len(morning_greetings) >= 3

    acks = {var.choose_task_ack(conv_id) for _ in range(4)}
    assert len(acks) >= 3

    completions = {var.choose_completion(conv_id, verified=True) for _ in range(4)}
    assert len(completions) >= 3
