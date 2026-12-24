from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from desktop_activity import DesktopActivityEngine, get_desktop_activity_engine
from friday_tools import execute_friday_tool


WIB = timezone(timedelta(hours=7))


def _ts_ms(year: int, month: int, day: int, hour: int, minute: int, tz=WIB) -> int:
    return int(datetime(year, month, day, hour, minute, tzinfo=tz).timestamp() * 1000)


def _sample_batch(anchor_date: datetime) -> dict:
    y, m, d = anchor_date.year, anchor_date.month, anchor_date.day
    return {
        "deviceId": "DESKTOP-TEST",
        "tzName": "Asia/Jakarta",
        "applications": [
            {
                "appId": "app_vscode",
                "displayName": "Visual Studio Code",
                "exeName": "code.exe",
                "exePath": r"C:\VSCode\Code.exe",
                "publisher": "Microsoft",
                "category": "development",
                "role": "application",
                "identitySource": "verified_signature",
                "confidence": "high",
                "firstSeenMs": _ts_ms(y, m, d, 9, 10),
                "lastSeenMs": _ts_ms(y, m, d, 11, 40),
                "launchCount": 3,
            },
            {
                "appId": "app_valorant",
                "displayName": "VALORANT",
                "exeName": "playvalorant.exe",
                "exePath": r"C:\Riot Games\VALORANT\live\playValorant.exe",
                "publisher": "Riot Games",
                "category": "gaming",
                "role": "game",
                "identitySource": "verified_signature",
                "confidence": "high",
                "firstSeenMs": _ts_ms(y, m, d, 10, 24),
                "lastSeenMs": _ts_ms(y, m, d, 11, 59),
                "launchCount": 2,
            },
            {
                "appId": "app_chrome",
                "displayName": "Google Chrome",
                "exeName": "chrome.exe",
                "exePath": r"C:\Chrome\chrome.exe",
                "publisher": "Google",
                "category": "research",
                "role": "application",
                "identitySource": "verified_signature",
                "confidence": "medium",
                "firstSeenMs": _ts_ms(y, m, d, 10, 2),
                "lastSeenMs": _ts_ms(y, m, d, 10, 24),
                "launchCount": 4,
            },
            {
                "appId": "app_spotify",
                "displayName": "Spotify",
                "exeName": "spotify.exe",
                "exePath": r"C:\Spotify\Spotify.exe",
                "publisher": "Spotify AB",
                "category": "media",
                "role": "application",
                "identitySource": "verified_signature",
                "confidence": "high",
                "firstSeenMs": _ts_ms(y, m, d, 12, 5),
                "lastSeenMs": _ts_ms(y, m, d, 12, 37),
                "launchCount": 1,
            },
        ],
        "events": [
            {
                "eventId": "ev_1",
                "appId": "app_vscode",
                "displayName": "Visual Studio Code",
                "category": "development",
                "eventType": "foreground_enter",
                "tsMs": _ts_ms(y, m, d, 9, 10),
                "source": "desktop_monitor",
            },
            {
                "eventId": "ev_2",
                "appId": "app_valorant",
                "displayName": "VALORANT",
                "category": "gaming",
                "eventType": "foreground_enter",
                "tsMs": _ts_ms(y, m, d, 10, 24),
                "source": "desktop_monitor",
            },
        ],
        "sessions": [
            {
                "sessionId": "s_vscode_1",
                "appId": "app_vscode",
                "displayName": "Visual Studio Code",
                "exeName": "code.exe",
                "category": "development",
                "role": "application",
                "confidence": "high",
                "identitySource": "verified_signature",
                "startTsMs": _ts_ms(y, m, d, 9, 10),
                "endTsMs": _ts_ms(y, m, d, 10, 2),
                "activeDurationMs": 52 * 60_000,
                "idleDurationMs": 2 * 60_000,
                "fullscreen": False,
                "mode": "focus",
                "eventRefs": ["ev_1"],
            },
            {
                "sessionId": "s_chrome_1",
                "appId": "app_chrome",
                "displayName": "Google Chrome",
                "exeName": "chrome.exe",
                "category": "research",
                "role": "application",
                "confidence": "medium",
                "identitySource": "verified_signature",
                "startTsMs": _ts_ms(y, m, d, 10, 2),
                "endTsMs": _ts_ms(y, m, d, 10, 24),
                "activeDurationMs": 22 * 60_000,
                "idleDurationMs": 0,
                "fullscreen": False,
                "mode": "focus",
                "eventRefs": [],
            },
            {
                "sessionId": "s_val_1",
                "appId": "app_valorant",
                "displayName": "VALORANT",
                "exeName": "playvalorant.exe",
                "category": "gaming",
                "role": "game",
                "confidence": "high",
                "identitySource": "verified_signature",
                "startTsMs": _ts_ms(y, m, d, 10, 24),
                "endTsMs": _ts_ms(y, m, d, 11, 59),
                "activeDurationMs": 95 * 60_000,
                "idleDurationMs": 0,
                "fullscreen": True,
                "mode": "gaming",
                "eventRefs": ["ev_2"],
            },
            {
                # Deliberate overlap test: starts 5 min before VALORANT ends
                "sessionId": "s_spotify_overlap",
                "appId": "app_spotify",
                "displayName": "Spotify",
                "exeName": "spotify.exe",
                "category": "media",
                "role": "application",
                "confidence": "high",
                "identitySource": "verified_signature",
                "startTsMs": _ts_ms(y, m, d, 11, 54),
                "endTsMs": _ts_ms(y, m, d, 12, 31),
                "activeDurationMs": 37 * 60_000,
                "idleDurationMs": 0,
                "fullscreen": False,
                "mode": "media",
                "eventRefs": [],
            },
        ],
    }


def test_schema_idempotent_ingest_and_deoverlap(tmp_path: Path):
    eng = DesktopActivityEngine(tmp_path)
    today = datetime.now(WIB)
    batch = _sample_batch(today)

    r1 = eng.ingest_batch(batch)
    r2 = eng.ingest_batch(batch)  # exact retry -> zero duplicate inflation!
    assert r1["ok"] is True
    assert r1["insertedEvents"] == 2
    assert r2["insertedEvents"] == 0

    with sqlite3.connect(str(eng.db_path)) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    expected_tables = {
        "applications",
        "application_identity_mappings",
        "activity_events",
        "activity_sessions",
        "daily_activity_summaries",
        "application_usage_aggregates",
        "activity_sync_state",
    }
    assert expected_tables.issubset(tables)

    summary = eng.query_summary(target_date=today.strftime("%Y-%m-%d"), range_kind="day")
    # Overlap of 5 min between VALORANT (ends 11:59) and Spotify (starts 11:54 -> clipped to 11:59..12:31 = 32m)
    assert summary["gamingMs"] == 95 * 60_000
    assert summary["mediaMs"] == 32 * 60_000
    assert summary["productivityMs"] == (52 + 22) * 60_000
    assert summary["longestSessionApp"] == "VALORANT"
    assert len(summary["provenanceSessionIds"]) == 4
    assert any("VALORANT: 1h 35m across 1 session." in f for f in summary["facts"])


def test_timezone_bucketing_and_last_opened(tmp_path: Path):
    eng = DesktopActivityEngine(tmp_path)
    # 2026-12-23T18:00:00Z -> Dec 23 UTC, Dec 24 WIB (+07:00)
    ts_start = int(datetime(2026, 12, 23, 18, 0, tzinfo=timezone.utc).timestamp() * 1000)
    ts_end = ts_start + 30 * 60_000
    eng.ingest_batch(
        {
            "deviceId": "DESKTOP-TZ",
            "tzName": "Asia/Jakarta",
            "applications": [
                {
                    "appId": "app_blender",
                    "displayName": "Blender",
                    "exeName": "blender.exe",
                    "category": "creative",
                    "role": "application",
                    "identitySource": "verified_signature",
                    "confidence": "high",
                    "firstSeenMs": ts_start,
                    "lastSeenMs": ts_end,
                    "launchCount": 1,
                }
            ],
            "events": [],
            "sessions": [
                {
                    "sessionId": "s_tz_1",
                    "appId": "app_blender",
                    "displayName": "Blender",
                    "exeName": "blender.exe",
                    "category": "creative",
                    "role": "application",
                    "confidence": "high",
                    "identitySource": "verified_signature",
                    "startTsMs": ts_start,
                    "endTsMs": ts_end,
                    "activeDurationMs": 30 * 60_000,
                }
            ],
        }
    )

    utc_sum = eng.query_summary(target_date="2026-12-23", tz_name="UTC")
    wib_sum = eng.query_summary(target_date="2026-12-24", tz_name="Asia/Jakarta")
    assert utc_sum["totalActiveMs"] == 30 * 60_000
    assert wib_sum["totalActiveMs"] == 30 * 60_000

    last = eng.find_last_opened("Blender", tz_name="Asia/Jakarta")
    assert last["found"] is True
    assert last["displayName"] == "Blender"
    assert "2026-12-24" in last["lastActiveLocal"]


def test_friday_whole_brain_prompt_context_tool_and_world_state(tmp_path: Path):
    eng = get_desktop_activity_engine(tmp_path)
    today = datetime.now(WIB)
    eng.ingest_batch(_sample_batch(today))

    # Unrelated question -> ZERO extra prompt tokens!
    assert eng.build_activity_prompt_context("What is the weather in Bekasi?") == ""

    # Relevant NL question -> grounded measured facts with zero hallucination!
    ctx = eng.build_activity_prompt_context("What did I do today on my PC?")
    assert "VALORANT" in ctx
    assert "1h 35m" in ctx
    assert "Visual Studio Code" in ctx
    assert "52m" in ctx

    # Promote ONE distilled summary into PersonalOS world state (never raw events)
    recorded: list[dict] = []
    fake_pos = SimpleNamespace(update_world_state=lambda **kwargs: recorded.append(kwargs))
    promoted = eng.promote_daily_summary_to_world_state(fake_pos, target_date=today.strftime("%Y-%m-%d"))
    assert promoted is True
    assert len(recorded) == 1
    assert recorded[0]["domain"] == "desktop_activity"
    assert recorded[0]["state_kind"] == "measured"

    # Real Friday tool execution path (`get_desktop_activity`)
    store = SimpleNamespace(workspace_dir=tmp_path)
    raw_out = asyncio.run(
        execute_friday_tool(
            "get_desktop_activity",
            {"range": "day", "date": today.strftime("%Y-%m-%d"), "include_timeline": True},
            store=store,
        )
    )
    parsed = json.loads(raw_out)
    assert parsed["ok"] is True
    assert parsed["gamingMs"] == 95 * 60_000
    assert len(parsed["timeline"]) == 4

    # Export & Clear history privacy lifecycle
    exported = eng.export_all()
    assert len(exported["sessions"]) == 4
    eng.clear_history()
    empty_sum = eng.query_summary(target_date=today.strftime("%Y-%m-%d"))
    assert empty_sum["sessionCount"] == 0
    empty_ctx = eng.build_activity_prompt_context("What did I do today?")
    assert "NO tracked sessions" in empty_ctx


def test_workflows_journal_project_activity_and_real_chat_pipeline(tmp_path: Path, monkeypatch):
    """Verifies end-to-end retrieval through the ACTUAL stream_friday_chat pipeline."""
    import friday_chat
    from snapshot_store import SnapshotStore

    eng = get_desktop_activity_engine(tmp_path)
    today = datetime.now(WIB)
    today_iso = today.strftime("%Y-%m-%d")
    eng.ingest_batch(_sample_batch(today))
    eng.upsert_workflow(
        "wf_aoi_dev",
        name="AOI Core Development",
        status="confirmed",
        project_name="AOI",
        app_ids=["app_vscode", "app_chrome"],
        app_names=["Visual Studio Code", "Google Chrome"],
        category_hint="development",
    )
    eng.save_journal_note(today_iso, "Wrapped Notch 2.0 workflow engine", ["AOI"])

    proj = eng.query_project_activity("AOI")
    assert proj["matchedSessions"] == 2
    assert proj["totalActiveMs"] == (52 + 22) * 60_000

    journal = eng.query_journal(today_iso)
    assert "AOI" in journal["confirmedProjects"]
    assert journal["userAnnotation"]["note"] == "Wrapped Notch 2.0 workflow engine"
    assert journal["notableTransitions"]

    captured_prompts: list[str] = []

    class _FakeResp:
        status_code = 200
        def raise_for_status(self):
            return None
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"Measured today: VALORANT 1h 35m and Visual Studio Code 52m."}}]}'
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            return False
        async def aclose(self):
            return None
        def stream(self, method, url, **kwargs):
            payload = kwargs.get("json") or {}
            msgs = payload.get("messages") or []
            sys_txt = "\n".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
            captured_prompts.append(sys_txt)
            return _FakeResp()

    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *a, **kw: {
            "configured": True,
            "provider": "openai",
            "mode": "openai",
            "base_url": "http://127.0.0.1:9999/v1",
            "api_key": "test-key",
            "model": "test-model",
            "models": ["test-model"],
            "label": "test-mock",
            "is_fallback": False,
        },
    )
    monkeypatch.setattr(friday_chat.httpx, "AsyncClient", _FakeClient)

    store = SnapshotStore(tmp_path)

    async def _collect():
        events = []
        async for chunk in friday_chat.stream_friday_chat(
            store=store,
            messages=[{"role": "user", "content": "What did I do today on my PC?"}],
            client_surface="desktop_notch",
        ):
            events.append(chunk)
        return events

    events = asyncio.run(_collect())
    assert events, "stream_friday_chat emitted zero chunks"
    assert captured_prompts, "LLM request did not capture system prompt"
    sys_prompt = captured_prompts[0]
    assert "VALORANT" in sys_prompt
    assert "1h 35m" in sys_prompt
    assert "Visual Studio Code" in sys_prompt
    assert "Wrapped Notch 2.0 workflow engine" in sys_prompt
    assert "AOI Core Development" in sys_prompt
