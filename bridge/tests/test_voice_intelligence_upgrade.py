"""End-to-end verification tests for Friday Voice Intelligence Upgrade (Scenarios A–F)."""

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
    APP_CAPABILITY_REGISTRY,
    ApplicationContext,
    ContextualTargetResolver,
    EntityContext,
)
from conversation_coordinator import ConversationCoordinator, PlanStep, TaskPlan
from response_style import ResponseStylePolicy


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "personal_os.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_scenario_a_spotify_context_continuity_and_native_uri(tmp_path: Path) -> None:
    """
    Scenario A:
      User: "Open Spotify." -> Spotify opens and registers in ApplicationContext.
      User: "Play Alkaleri." -> Resolves target=Spotify (context_source=previous_app_launch),
      uses native spotify: URI adapter (`local.app.play_media`), NEVER substitutes a browser!
    """
    coord = _make_coord(tmp_path)

    async def _fake_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        assert step.args["target_app"] == "Spotify"
        assert "alkaleri" in step.args["query"].lower()
        return {
            "ok": True,
            "summary": "Prepared Spotify URI for Alkaleri",
            "evidence": {
                "target_app": "Spotify",
                "app_id": "spotify",
                "uri": "spotify:track:6rqhFgbbKwnb9MLmUQDhG6",
                "adapter": "spotify_uri_direct",
                "direct_entity": True,
                "direct_match_title": "Alkaleri",
                "query": "Alkaleri",
            },
        }

    coord.register_executor("bridge.media.resolve_uri", _fake_resolve)

    async def _run() -> None:
        r1 = await coord.handle_utterance(
            conversation_id="conv-a",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            registered_protocols=["spotify:"],
        )
        assert r1["task"] is not None
        launch_tid = r1["task"]["task_id"]
        assert r1["dispatch_to_client"][0]["capability"] == "local.launch_app"
        assert r1["dispatch_to_client"][0]["args"]["target"] == "Spotify"

        # Desktop verifies Spotify launched
        await coord.submit_observation(
            conversation_id="conv-a",
            task_id=launch_tid,
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )
        snap1 = coord.get_active_snapshot("conv-a")
        assert snap1["app_context"]["last_launched_app"] == "Spotify"
        assert snap1["app_context"]["expired"] is False

        # Follow-up WITHOUT mentioning Spotify explicitly
        r2 = await coord.handle_utterance(
            conversation_id="conv-a",
            raw_transcript="Play Alkaleri.",
            client_id="desk-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r2["task"] is not None
        play_tid = r2["task"]["task_id"]
        assert r2["task"]["domain"] == "media_playback"
        assert r2["task"]["target_app"] == "Spotify"
        assert r2["task"]["parent_task_id"] == launch_tid
        assert r2["streams"]["understanding"]["meta"]["target"]["target_app"] == "Spotify"
        assert r2["streams"]["understanding"]["meta"]["target"]["context_source"] == "previous_app_launch"

        # Zero-browser native Spotify flow routes directly to local.spotify.play (no bridge.media.resolve_uri hop)
        await asyncio.sleep(0.06)
        snap2 = coord.get_active_snapshot("conv-a")
        play_step = next(s for s in snap2["active_task"]["steps"] if s["capability"] == "local.spotify.play")
        assert play_step["status"] == "awaiting_client"
        assert "alkaleri" in str(play_step["args"].get("query") or "").lower()

        # Desktop confirms Spotify opened & playback confirmed
        await coord.submit_observation(
            conversation_id="conv-a",
            task_id=play_tid,
            step_id=play_step["step_id"],
            observation={
                "ok": True,
                "summary": "Playing Alkaleri on Spotify.",
                "evidence": {
                    "target_app": "Spotify",
                    "opened_in_app": True,
                    "playing": True,
                    "observed_title": "Alkaleri",
                    "playback_confirmed": True,
                    "playback_verified": True,
                    "playback_state": "playback_verified",
                    "direct_match_title": "Alkaleri",
                },
            },
        )
        snap3 = coord.get_active_snapshot("conv-a")
        assert snap3["active_task"]["status"] == "verified"
        assert snap3["active_task"]["findings_summary"] == "Playing Alkaleri on Spotify."

    asyncio.run(_run())


def test_scenario_b_explicit_target_override_search_and_app_switch(tmp_path: Path) -> None:
    """
    Scenario B:
      - Explicit "Play Alkaleri on YouTube" overrides active Spotify context.
      - "Wait, use YouTube instead" supersedes active Spotify playback while preserving Spotify launch.
      - "Search for Alkaleri lyrics" stays Web Search (not Spotify).
      - "Now open Discord" switches app context to Discord.
    """
    coord = _make_coord(tmp_path)

    async def _run() -> None:
        # 1. Open Spotify and confirm
        r_open = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        spot_tid = r_open["task"]["task_id"]
        await coord.submit_observation(
            conversation_id="conv-b",
            task_id=spot_tid,
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        # 2. Explicit YouTube request overrides Spotify context!
        r_yt = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Play Alkaleri on YouTube.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_yt["task"]["target_app"] == "YouTube"
        assert r_yt["streams"]["understanding"]["meta"]["target"]["context_source"] == "explicit_utterance"
        play_step = next(s for s in r_yt["task"]["steps"] if s["step_id"] == "s-media-play")
        assert play_step["capability"] == "local.open_url"

        # 3. Search for lyrics stays Web Search, NOT Spotify!
        r_search = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Search for Alkaleri lyrics.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_search["task"]["domain"] == "search"
        assert r_search["task"]["target_app"] == "Web Search"
        assert r_search["dispatch_to_client"][0]["capability"] == "local.open_url"

        # 4. Mid-flight switch: Start Spotify playback, then say "Wait, use YouTube instead."
        async def _slow_spotify_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
            if step.args.get("app_id") == "spotify":
                await asyncio.sleep(0.4)
            return {
                "ok": True,
                "summary": "resolved",
                "evidence": {
                    "target_app": step.args.get("target_app"),
                    "uri": "spotify:search:Alkaleri",
                    "url": "https://www.youtube.com/results?search_query=Alkaleri",
                },
            }

        coord.register_executor("bridge.media.resolve_uri", _slow_spotify_resolve)
        r_sp = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Play Alkaleri on Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        sp_play_tid = r_sp["task"]["task_id"]
        r_sw = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Wait, use YouTube instead.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        st = coord.get_or_create_state("conv-b")
        # Earlier Spotify playback task superseded; original completed Spotify launch preserved!
        assert st.tasks[sp_play_tid].status == "superseded"
        assert st.tasks[spot_tid].status == "verified"
        assert r_sw["task"]["target_app"] == "YouTube"

        # 5. "Now open Discord." updates app context to Discord
        r_disc = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Now open Discord.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        disc_tid = r_disc["task"]["task_id"]
        await coord.submit_observation(
            conversation_id="conv-b",
            task_id=disc_tid,
            step_id="s1",
            observation={"ok": True, "summary": "Discord is open.", "evidence": {"app": "Discord", "launched": True}},
        )
        assert coord.get_active_snapshot("conv-b")["app_context"]["last_launched_app"] == "Discord"

    asyncio.run(_run())


def test_scenario_c_implicit_pronouns_album_skip_and_volume(tmp_path: Path) -> None:
    """
    Scenario C:
      "Open Spotify." -> "Play Alkaleri." -> "Play their latest album." -> "Skip this." -> "Lower the volume."
    """
    coord = _make_coord(tmp_path)

    async def _fast_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        q = str(step.args.get("query") or "")
        return {
            "ok": True,
            "summary": f"Resolved {q}",
            "evidence": {"target_app": "Spotify", "uri": f"spotify:search:{q}", "direct_match_title": q},
        }

    coord.register_executor("bridge.media.resolve_uri", _fast_resolve)

    async def _run() -> None:
        r1 = await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        await coord.submit_observation(
            conversation_id="conv-c",
            task_id=r1["task"]["task_id"],
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Play Alkaleri.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )

        # "Play their latest album." -> resolves pronoun "their" -> "Alkaleri" on Spotify!
        r_alb = await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Play their latest album.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_alb["task"]["target_app"] == "Spotify"
        assert "alkaleri" in r_alb["task"]["goal"].lower()
        assert r_alb["interpreted"]["resolved_references"].get("pronoun:their") == "Alkaleri"

        # "Skip this." -> media_control next targeting Spotify
        r_skip = await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Skip this.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        assert r_skip["task"]["domain"] == "media_control"
        assert r_skip["task"]["target_app"] == "Spotify"
        skip_step = next(s for s in r_skip["task"]["steps"] if s["capability"] == "local.media_control")
        assert skip_step["args"]["media_action"] == "next"

        # "Lower the volume." -> volume control
        r_vol = await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Lower the volume.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        vol_step = next(s for s in r_vol["task"]["steps"] if s["capability"] == "local.volume")
        assert vol_step["args"]["direction"] == "down"

    asyncio.run(_run())


def test_scenarios_d_and_e_concurrent_tasks_and_targeted_cancellation(tmp_path: Path) -> None:
    """
    Scenarios D & E:
      1. "Open Spotify." + "Also check my network status." -> run concurrently as two independent tasks.
      2. "Play Alkaleri on Spotify." while network check is running -> "Actually, stop that."
         cancels ONLY the playback task while preserving the unrelated network diagnostic task!
    """
    coord = _make_coord(tmp_path)

    async def _slow_resolve(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        await asyncio.sleep(0.5)
        return {"ok": True, "summary": "ok", "evidence": {"uri": "spotify:search:Alkaleri"}}

    coord.register_executor("bridge.media.resolve_uri", _slow_resolve)

    async def _run() -> None:
        r_open = await coord.handle_utterance(
            conversation_id="conv-de",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        open_tid = r_open["task"]["task_id"]

        # Concurrent unrelated task while Spotify launch is still awaiting desktop observation
        r_net = await coord.handle_utterance(
            conversation_id="conv-de",
            raw_transcript="Also check my network status.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        net_tid = r_net["task"]["task_id"]
        assert net_tid != open_tid
        assert r_net["task"]["domain"] == "network_diagnostics"

        snap = coord.get_active_snapshot("conv-de")
        live_ids = {t["task_id"] for t in snap["active_tasks"]}
        assert open_tid in live_ids and net_tid in live_ids

        # Complete Spotify launch so context is set
        await coord.submit_observation(
            conversation_id="conv-de",
            task_id=open_tid,
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )

        # Start Spotify playback concurrently alongside still-running network check
        r_play = await coord.handle_utterance(
            conversation_id="conv-de",
            raw_transcript="Play Alkaleri on Spotify.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        play_tid = r_play["task"]["task_id"]

        # Scenario E: "Actually, stop that." cancels ONLY Spotify playback, keeps network check intact!
        r_stop = await coord.handle_utterance(
            conversation_id="conv-de",
            raw_transcript="Actually, stop that.",
            client_id="desk-1",
            client_capabilities=["desktop_local"],
        )
        st = coord.get_or_create_state("conv-de")
        assert st.tasks[play_tid].status == "cancelled"
        assert st.tasks[net_tid].status not in {"cancelled", "superseded", "failed"}
        assert "still running" in r_stop["dialogue"]["display_text"].lower()

    asyncio.run(_run())


def test_scenario_f_natural_response_policy_and_6_level_precedence() -> None:
    """
    Scenario F + Precedence / Expiration guardrails:
      - Strips developer jargon from everyday spoken responses.
      - Keeps technical detail when troubleshooting is requested.
      - Never claims playback confirmed when only opened_in_app=True.
      - Enforces 6-level precedence and TTL expiration.
    """
    assert ResponseStylePolicy.sanitize_for_speech(
        "Network connectivity has been restored following a transient connectivity interruption."
    ) == "Your internet connection is back."
    assert ResponseStylePolicy.sanitize_for_speech(
        "The operation is pending asynchronous execution completion."
    ) == "I'm still waiting for it to finish."
    assert ResponseStylePolicy.sanitize_for_speech(
        "An exception occurred during the application activation process."
    ) == "I couldn't open that app. Want me to try again?"

    # Honest media phrasing: opened vs verified playback (allows anti-repeat phrasing rotation)
    opened_only = ResponseStylePolicy.format_media_result(
        entity="Alkaleri", target_app="Spotify", ok=True, playback_confirmed=False, opened_in_app=True
    )
    assert "confirm" in opened_only.spoken_text.lower() or "waiting" in opened_only.spoken_text.lower()
    assert "spotify" in opened_only.spoken_text.lower()
    playing = ResponseStylePolicy.format_media_result(
        entity="Alkaleri", target_app="Spotify", ok=True, playback_confirmed=True, opened_in_app=True
    )
    assert "alkaleri" in playing.spoken_text.lower() and "spotify" in playing.spoken_text.lower()
    assert playing.spoken_text in {
        "Playing Alkaleri on Spotify.",
        "Got Alkaleri going on Spotify.",
        "Now playing Alkaleri in Spotify.",
        "Queued up Alkaleri on Spotify — enjoy.",
    }

    # Troubleshooting style preserves technical error detail when asked
    fail_everyday = ResponseStylePolicy.format_app_failed("Spotify", "ShellExecuteW code 2", user_text="Open Spotify")
    assert "ShellExecuteW" not in fail_everyday.spoken_text
    fail_debug = ResponseStylePolicy.format_app_failed("Spotify", "ShellExecuteW code 2", user_text="Why did it fail?")
    assert "ShellExecuteW code 2" in fail_debug.spoken_text

    # 6-level precedence & expiration
    ctx = ApplicationContext()
    ctx.record_launched("Spotify", verified=True, now_ms=1000)
    ctx.update_desktop_telemetry(foreground_app="VLC Media Player")
    ctx.set_user_preference("media", "YouTube")

    # Level 1 beats Level 3
    r_exp = ContextualTargetResolver.resolve_target(intent="media_play", explicit_app="YouTube", app_context=ctx, now_ms=2000)
    assert r_exp.target_app == "YouTube" and r_exp.context_source == "explicit_utterance"

    # Level 3 (previous launch) beats Level 4 (foreground) & Level 5 (preference)
    r_ctx = ContextualTargetResolver.resolve_target(intent="media_play", explicit_app=None, app_context=ctx, now_ms=2000)
    assert r_ctx.target_app == "Spotify" and r_ctx.context_source == "previous_app_launch"

    # After TTL expiration, Level 3 does NOT override Level 5 preference (VLC doesn't support media_play)
    r_expired = ContextualTargetResolver.resolve_target(
        intent="media_play", explicit_app=None, app_context=ctx, now_ms=1000 + ctx.DEFAULT_TTL_MS + 5000
    )
    assert r_expired.target_app == "YouTube" and r_expired.context_source == "user_preference"

    # Spotify URI conversion never produces a browser URL
    uri_direct = APP_CAPABILITY_REGISTRY.build_spotify_uri(
        spotify_web_url="https://open.spotify.com/album/4aawyAB9vmqN3uQ7FjRGTy"
    )
    assert uri_direct["uri"] == "spotify:album:4aawyAB9vmqN3uQ7FjRGTy"
    uri_search = APP_CAPABILITY_REGISTRY.build_spotify_uri(query="Alkaleri latest album")
    assert uri_search["uri"].startswith("spotify:search:")
