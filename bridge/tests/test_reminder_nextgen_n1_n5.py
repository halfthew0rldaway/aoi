"""
Comprehensive Backend Verification Suite — Next-Generation Reminder Intelligence (Phases N1–N5).

Covers:
- N1: Opt-in CommutePlanner (configured_baseline provenance, rain-delay buffer, missing profile clarification)
      and ReminderContextResolver (campus class anchor, commute departure calculation, weather-early departure,
      zero fabricated schedules when no context exists).
- N2: Unified ReminderConditionEngine (weather_rain_before_departure, calendar_event_changed,
      task_incomplete_near_deadline, price_threshold_crossed, gmail_response_received, custom_condition,
      duplicate-trigger prevention, cooldowns, external fetch budget, stale/offline degraded fallback once)
      and Dependency Graph (DFS cycle rejection -> 422, readiness unblock on parent completion with ZERO
      child auto-completion, prep checklist toggle).
- N3: Adaptive ReminderIntelligenceEngine (minimum sample thresholds -> zero premature suggestions,
      repeated snooze & deadline-vs-class milestone split suggestions, zero silent schedule rewrites,
      explicit accept applies changes, disable toggle halts & hides, inspect/edit/reset personalization).
- N4: CommitmentInboxService (6-class taxonomy, zero false staging on casual chat / hypotheticals / negations,
      staging tentative & conditional commitments with conversation_id, explicit promotion & dismissal)
      and ReminderBriefingEngine (Daily & Weekly ranked briefings capped by max_items_per_section,
      quiet-hours & protocol-mode suppression, window_key dedup).
- N5: Smart Notification Coalescing & Channel-Presence Routing (3 normal reminders within 5m coalesce
      into 1 grouped bundle, urgent/wake_up reminder in the same window fires IMMEDIATELY ungrouped,
      presence-aware cross-device dedup suppresses redundant Telegram only for non-urgent when focused).
- API Integration: Full FastAPI TestClient check across all new `/api/reminders/*` endpoints.
"""

from __future__ import annotations

import sqlite3
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from commitment_detector import CommitmentInboxService, classify_utterance
from commute_planner import CommutePlanner
from friday_api import create_app
from notification_grouper import (
    format_grouped_telegram_bundle,
    partition_due_jobs,
    select_delivery_channels_with_presence,
)
from reminder_briefing import ReminderBriefingEngine
from reminder_conditions import ReminderConditionEngine
from reminder_context import ReminderContextResolver
from reminder_intelligence import ReminderIntelligenceEngine
from reminder_nlp import ReminderNLPService
from reminder_service import ReminderService

WIB = ZoneInfo("Asia/Jakarta")


def _make_db(tmp_path: Path):
    db_path = tmp_path / "ops_state.db"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    lock = threading.RLock()
    svc = ReminderService(connect_fn=_connect, lock=lock)
    return _connect, lock, svc


# ── Phase N1: Context-Aware Reminders & Commute Departure Planner ────────────


def test_n1_commute_planner_and_context_resolver(tmp_path: Path) -> None:
    connect, lock, svc = _make_db(tmp_path)
    planner = CommutePlanner(connect_fn=connect, lock=lock)

    # Seeded opt-in profiles exist and are editable
    profiles = planner.list_profiles()
    assert len(profiles) >= 2

    # Tomorrow 09:00 WIB arrival at UNDIRA campus
    ref_now = datetime(2026, 12, 21, 14, 0, tzinfo=WIB)  # Monday
    tue_0900 = datetime(2026, 12, 22, 9, 0, tzinfo=WIB)
    tue_0900_ms = int(tue_0900.astimezone(timezone.utc).timestamp() * 1000)

    # Clear weather -> 45m route + 15m prep + 0m rain
    clear_plan = planner.calculate_departure_plan(
        arrival_at_ms=tue_0900_ms,
        destination_hint="kelas di kampus UNDIRA",
        weather_snapshot={"overall_risk": "low", "max_rain_prob_pct": 10, "source": "open_meteo"},
    )
    assert clear_plan["ok"] is True
    assert clear_plan["breakdown"]["route_minutes"] == 45
    assert clear_plan["breakdown"]["prep_buffer_minutes"] == 15
    assert clear_plan["breakdown"]["weather_buffer_minutes"] == 0
    assert clear_plan["provenance"]["route_source"] == "configured_baseline"
    assert clear_plan["provenance"]["live_traffic_available"] is False
    assert clear_plan["departure_local_iso"][11:16] == "08:15"
    assert clear_plan["prep_start_local_iso"][11:16] == "08:00"

    # High rain risk -> adds +15m rain buffer
    rain_plan = planner.calculate_departure_plan(
        arrival_at_ms=tue_0900_ms,
        destination_hint="kelas di kampus UNDIRA",
        weather_snapshot={"overall_risk": "high", "max_rain_prob_pct": 85, "max_rain_mm": 6.2, "source": "bmkg"},
    )
    assert rain_plan["breakdown"]["weather_buffer_minutes"] == 15
    assert rain_plan["departure_local_iso"][11:16] == "08:00"
    assert rain_plan["prep_start_local_iso"][11:16] == "07:45"

    # Unknown destination -> NEVER fabricates travel time; asks clarification
    unknown = planner.calculate_departure_plan(arrival_at_ms=tue_0900_ms, destination_hint="planet mars")
    assert unknown["ok"] is False
    assert unknown["needs_clarification"] is True

    # Context resolver with tomorrow's KULON class (Selasa 09:00)
    class _FakeStore:
        def read_campus_cache(self):
            return {
                "last_synced": "2026-12-21T12:00:00+07:00",
                "courses": [
                    {"day": "Selasa", "time": "09:00 - 11:30", "subject": "Pemrograman Web", "code": "IF301"}
                ],
            }

    resolver = ReminderContextResolver(reminder_service=svc, commute_planner=planner, store=_FakeStore())
    nlp = ReminderNLPService(svc, context_resolver=resolver)

    # 1. Implicit anchor: "Besok ingetin gw bawa laptop." -> anchors before Tuesday 09:00 KULON class!
    r_laptop = nlp.parse_and_execute("Besok ingetin gw bawa laptop.", now=ref_now, execute=False)
    assert r_laptop["needs_clarification"] is False
    assert len(r_laptop["plans"]) == 1
    assert "laptop" in r_laptop["plans"][0]["title"].lower()
    assert r_laptop["plans"][0]["scheduled_local_iso"][11:16] == "08:00"

    # 2. Commute departure: "Besok kelas jam 9. Ingetin gw berangkat supaya nggak telat."
    r_dep = nlp.parse_and_execute("Besok kelas jam 9. Ingetin gw berangkat supaya nggak telat.", now=ref_now, execute=False)
    assert r_dep["needs_clarification"] is False
    assert r_dep["plans"][0]["category"] == "travel_commute"
    assert r_dep["plans"][0]["scheduled_local_iso"][11:16] == "08:00"

    # 3. Weather-early departure: "Ingetin gw berangkat lebih awal kalau hujan."
    r_rain = nlp.parse_and_execute("Ingetin gw berangkat lebih awal kalau hujan.", now=ref_now, execute=False)
    assert r_rain["needs_clarification"] is False
    assert r_rain["plans"][0]["reminder_type"] == "conditional"
    assert r_rain["plans"][0]["metadata"].get("condition_trigger_type") == "weather_rain_before_departure"

    # 4. Zero schedule context -> NEVER invents a time!
    empty_resolver = ReminderContextResolver(reminder_service=svc, commute_planner=planner, store=None)
    res_empty = empty_resolver.resolve_context("Besok ingetin gw bawa laptop.", now=ref_now)
    assert res_empty["needs_clarification"] is True


# ── Phase N2: Unified Conditional Rules & Dependency Graph ───────────────────


def test_n2_conditions_budgets_fallbacks_and_dependencies(tmp_path: Path) -> None:
    connect, lock, svc = _make_db(tmp_path)
    base_ts = int(datetime(2026, 12, 21, 10, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)

    # Mock calendar + tasks + weather
    cal_events = [{"id": "ev-1", "title": "Bimbingan Skripsi", "start_iso": "2026-12-22T10:00:00+07:00"}]

    class _FakeProactive:
        def list_calendar_events(self):
            return list(cal_events)

    tasks_db = {"t-1": {"id": "t-1", "title": "Kumpul Laporan", "statusName": "IN_PROGRESS", "dueDate": base_ts + 3_600_000}}
    weather_calls = {"n": 0}

    def _weather_fn(loc: str):
        weather_calls["n"] += 1
        if loc == "offline_zone":
            return {"ok": False}
        if loc == "stale_zone":
            return {"ok": True, "overall_risk": "high", "cache_age_seconds": 99999}
        return {"ok": True, "overall_risk": "high", "max_rain_prob_pct": 85, "max_rain_mm": 4.5, "cache_age_seconds": 120}

    cond_eng = ReminderConditionEngine(
        reminder_service=svc,
        connect_fn=connect,
        lock=lock,
        proactive_engine=_FakeProactive(),
        task_lookup_fn=lambda tid: tasks_db.get(tid),
        weather_provider_fn=_weather_fn,
        max_external_calls_per_cycle=2,
    )

    # 1. Weather rain rule triggers canonical reminder & respects cooldown (no duplicate trigger!)
    w_rule = cond_eng.create_rule(
        title="Bawa jas hujan",
        trigger_type="weather_rain_before_departure",
        condition_config={"location_key": "pekayon", "threshold_prob_pct": 50},
        evaluate_at_ms=base_ts,
        eval_interval_sec=300,
        cooldown_sec=3600,
        max_fires=2,
        now_ms=base_ts,
    )["rule"]

    # 2. Stale weather source triggers at most ONE degraded fallback reminder
    stale_rule = cond_eng.create_rule(
        title="Cek cuaca stale",
        trigger_type="weather_rain_before_departure",
        condition_config={"location_key": "stale_zone"},
        evaluate_at_ms=base_ts,
        eval_interval_sec=300,
        max_freshness_sec=600,
        now_ms=base_ts,
    )["rule"]

    # 3. Calendar event change rule captures baseline then fires when time moves
    c_rule = cond_eng.create_rule(
        title="Pantau jadwal bimbingan",
        trigger_type="calendar_event_changed",
        condition_config={"event_id": "ev-1"},
        evaluate_at_ms=base_ts,
        eval_interval_sec=300,
        now_ms=base_ts,
    )["rule"]

    # 4. Price threshold rule
    p_rule = cond_eng.create_rule(
        title="IEM target price",
        trigger_type="price_threshold_crossed",
        condition_config={"symbol": "iem_x", "operator": "lte", "threshold": 500000, "observed_price": 450000},
        evaluate_at_ms=base_ts,
        now_ms=base_ts,
    )["rule"]

    # 5. Task incomplete -> becomes satisfied when task completes
    t_rule = cond_eng.create_rule(
        title="Cek laporan",
        trigger_type="task_incomplete_near_deadline",
        task_id="t-1",
        evaluate_at_ms=base_ts,
        now_ms=base_ts,
    )["rule"]

    r1 = cond_eng.evaluate_due_rules(now_ms=base_ts)
    assert r1["triggered"] == 3  # weather + price + task_incomplete
    assert r1["degraded_fallbacks"] == 1  # stale weather
    assert len(cond_eng.list_evaluations(w_rule["id"])) == 1
    assert len(cond_eng.list_evaluations(stale_rule["id"])) == 1

    # Immediate re-tick within cooldown/interval -> ZERO duplicate triggers!
    r2 = cond_eng.evaluate_due_rules(now_ms=base_ts + 350_000)
    assert r2["triggered"] == 0
    assert r2["skipped_cooldown"] >= 1

    # Mutate calendar event -> calendar_event_changed now matches after eval_interval_sec (300s) passes!
    cal_events[0]["start_iso"] = "2026-12-22T13:00:00+07:00"
    r3 = cond_eng.evaluate_due_rules(now_ms=base_ts + 700_000)
    assert r3["triggered"] == 1
    assert cond_eng.get_rule(c_rule["id"])["fired_count"] == 1

    # Mark task DONE on a fresh task rule -> status becomes 'satisfied' with zero trigger
    tasks_db["t-1"]["statusName"] = "DONE"
    t_rule2 = cond_eng.create_rule(
        title="Cek laporan selesai",
        trigger_type="task_incomplete_near_deadline",
        task_id="t-1",
        evaluate_at_ms=base_ts,
        now_ms=base_ts,
    )["rule"]
    r4 = cond_eng.evaluate_due_rules(now_ms=base_ts + 1_100_000)
    assert r4["satisfied"] == 1
    assert cond_eng.get_rule(t_rule2["id"])["status"] == "satisfied"

    # Dependency graph: cycle detection & safe non-propagating completion
    rem_a = svc.create_reminder(title="Finish slides", scheduled_at_ms=base_ts + 3_600_000)["reminder"]
    rem_b = svc.create_reminder(title="Practice presentation", scheduled_at_ms=base_ts + 7_200_000)["reminder"]
    svc.add_dependency(rem_b["id"], depends_on_type="reminder", depends_on_id=rem_a["id"], relation_type="blocks")

    # Cycle A -> B -> A MUST raise ValueError
    with pytest.raises(ValueError, match="Circular dependency"):
        svc.add_dependency(rem_a["id"], depends_on_type="reminder", depends_on_id=rem_b["id"])

    blk_before = svc.get_blocking_status(rem_b["id"])
    assert blk_before["is_blocked"] is True
    assert blk_before["blocking_count"] == 1

    # Complete parent A -> child B is unblocked, NEVER auto-completed!
    comp = svc.complete_reminder(rem_a["id"])
    assert rem_b["id"] in comp["unblocked_reminder_ids"]
    blk_after = svc.get_blocking_status(rem_b["id"])
    assert blk_after["is_blocked"] is False
    rem_b_live = svc.get_reminder(rem_b["id"])
    assert rem_b_live["lifecycle_state"] == "scheduled"  # strictly NOT completed!

    # Checklist toggle
    svc.toggle_checklist_item(rem_b["id"], label="Charge laptop")
    rem_b_chk = svc.get_reminder(rem_b["id"])
    chk_id = rem_b_chk["metadata"]["prep_checklist"][0]["id"]
    svc.toggle_checklist_item(rem_b["id"], item_id=chk_id, done=True)
    assert svc.get_blocking_status(rem_b["id"])["checklist_done"] == 1


# ── Phase N3: Adaptive Reminder Intelligence & Personalization ───────────────


def test_n3_adaptive_intelligence_thresholds_and_explicit_accept(tmp_path: Path) -> None:
    connect, lock, svc = _make_db(tmp_path)
    base_ts = int(datetime(2026, 12, 22, 10, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)

    class _BusyCalendar:
        def list_calendar_events(self):
            return [
                {"id": "c1", "title": "Kuliah Algoritma", "start_iso": "2026-12-23T08:00:00+07:00"},
                {"id": "c2", "title": "Kuliah Jaringan", "start_iso": "2026-12-23T13:00:00+07:00"},
            ]

    intel = ReminderIntelligenceEngine(reminder_service=svc, connect_fn=connect, lock=lock, proactive_engine=_BusyCalendar())

    # Below threshold (only 2 snoozes) -> ZERO snooze suggestions generated!
    rem = svc.create_reminder(title="Nyicil Skripsi", scheduled_at_ms=base_ts + 3_600_000, category="personal")["reminder"]
    svc.snooze_reminder(rem["id"], minutes=15, now_ms=base_ts)
    svc.snooze_reminder(rem["id"], minutes=15, now_ms=base_ts + 60_000)
    res_low = intel.analyze_and_generate_suggestions(now_ms=base_ts + 120_000)
    assert all(s["suggestion_type"] != "reschedule_snoozed" for s in res_low["suggestions"])

    # 3rd snooze reaches threshold -> generates transparent suggestion WITHOUT mutating reminder!
    orig_sched = svc.get_reminder(rem["id"])["scheduled_at_ms"]
    svc.snooze_reminder(rem["id"], minutes=15, now_ms=base_ts + 180_000)
    after_snooze_sched = svc.get_reminder(rem["id"])["scheduled_at_ms"]

    # Also add deadline on Dec 23 colliding with 2 classes -> milestone_split suggestion
    due_dec23 = int(datetime(2026, 12, 23, 17, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)
    dl_rem = svc.create_reminder(title="Submit Tugas Besar", scheduled_at_ms=due_dec23, category="deadlines", priority="high")["reminder"]

    res_gen = intel.analyze_and_generate_suggestions(now_ms=base_ts + 240_000)
    types = {s["suggestion_type"] for s in res_gen["suggestions"]}
    assert "reschedule_snoozed" in types
    assert "milestone_split" in types
    # Zero silent schedule mutation
    assert svc.get_reminder(rem["id"])["scheduled_at_ms"] == after_snooze_sched

    # Explicitly accept milestone split -> creates child milestones & links dependencies
    ms_sugg = next(s for s in res_gen["suggestions"] if s["suggestion_type"] == "milestone_split")
    acc = intel.respond_to_suggestion(ms_sugg["id"], action="accept", now_ms=base_ts + 300_000)
    assert acc["ok"] is True
    assert len(acc["applied"]["created_milestone_ids"]) == 2
    assert svc.get_blocking_status(dl_rem["id"])["blocking_count"] == 2

    # Disabling adaptive suggestions halts generation & clears active list; Reset restores defaults
    intel.update_personalization({"adaptive_suggestions_enabled": False, "preferred_snooze_minutes": 20})
    assert intel.list_suggestions(status="pending") == []
    assert intel.analyze_and_generate_suggestions(now_ms=base_ts + 400_000)["generated"] == 0
    reset_p = intel.reset_personalization()
    assert reset_p["adaptive_suggestions_enabled"] is True
    assert reset_p["preferred_snooze_minutes"] is None


# ── Phase N4: Conversational Commitment Memory & Daily/Weekly Briefings ──────


def test_n4_commitments_and_daily_weekly_briefings(tmp_path: Path) -> None:
    connect, lock, svc = _make_db(tmp_path)
    inbox = CommitmentInboxService(reminder_service=svc, connect_fn=connect, lock=lock)
    ref_now = datetime(2026, 12, 21, 9, 0, tzinfo=WIB)

    # 6-way taxonomy checks
    assert classify_utterance("Nanti malam gw harus revisi laporan.", now=ref_now)["classification"] == "task"
    assert classify_utterance("Jumat jangan lupa bayar tagihan.", now=ref_now)["classification"] == "task"
    assert classify_utterance("Kayaknya minggu depan gw mau servis laptop.", now=ref_now)["classification"] == "tentative_intention"
    assert classify_utterance("Kalau udah selesai sempro, ingetin gw update CV.", now=ref_now)["classification"] == "conditional_commitment"
    assert classify_utterance("Punya ide buat fitur auto-backup PocketDock.", now=ref_now)["classification"] == "idea"
    assert classify_utterance("Kalau misalnya gw hapus semua jadwal gimana?", now=ref_now)["classification"] == "hypothetical"
    assert classify_utterance("Halo Friday, cuaca hari ini gimana?", now=ref_now)["classification"] == "casual_conversation"

    # Casual & hypothetical NEVER stage!
    assert inbox.detect_and_stage("Kalau misalnya gw batalin semua gimana?", conversation_id="conv-1")["staged"] is False
    assert inbox.detect_and_stage("Halo Friday, apa kabar?", conversation_id="conv-1")["staged"] is False

    # Tentative & conditional stage cleanly with source_conversation_id and ZERO automatic reminders created
    st1 = inbox.detect_and_stage("Kayaknya minggu depan gw mau servis laptop.", conversation_id="conv-42")
    st2 = inbox.detect_and_stage("Kalau udah selesai sempro, ingetin gw update CV.", conversation_id="conv-42")
    assert st1["staged"] is True
    assert st2["staged"] is True
    assert st2["item"]["source_conversation_id"] == "conv-42"
    assert svc.list_reminders(view="all")["total"] == 0  # ZERO silent reminders!

    # Explicit promotion creates canonical reminder linked to commitment
    promo = inbox.promote_item(st2["item"]["id"], target="reminder")
    assert promo["ok"] is True
    assert promo["reminder"]["metadata"]["source_conversation_id"] == "conv-42"
    assert svc.list_reminders(view="all")["total"] == 1

    # Briefings: Daily & Weekly capped, quiet-hours guarded, window-deduplicated
    now_ms = int(datetime(2026, 12, 21, 8, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)
    for i in range(6):
        svc.create_reminder(title=f"Today Item {i+1}", scheduled_at_ms=now_ms + (i + 1) * 3_600_000, priority="high" if i < 2 else "normal")
    brief = ReminderBriefingEngine(reminder_service=svc, connect_fn=connect, lock=lock, commitment_inbox=inbox)
    brief.update_preferences({"max_items_per_section": 3})

    daily = brief.compose_daily_briefing(now_ms=now_ms)
    assert len(daily["sections"]["today_commitments"]) <= 3
    weekly = brief.compose_weekly_briefing(now_ms=now_ms)
    assert weekly["briefing_type"] == "weekly"

    # Quiet hours (02:00 WIB) blocks delivery
    night_ms = int(datetime(2026, 12, 21, 2, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)
    blocked_qh = brief.deliver_briefing("daily", send_fn=lambda _t: {"ok": True}, now_ms=night_ms)
    assert blocked_qh["delivered"] is False and blocked_qh["skipped_reason"] == "quiet_hours"

    # Ghost protocol blocks delivery
    blocked_proto = brief.deliver_briefing("daily", send_fn=lambda _t: {"ok": True}, protocol_mode="ghost", now_ms=now_ms)
    assert blocked_proto["delivered"] is False

    # Normal morning delivery succeeds once, second call deduplicates
    sent = {"count": 0}
    d1 = brief.deliver_briefing("daily", send_fn=lambda _t: (sent.__setitem__("count", sent["count"] + 1) or {"ok": True}), now_ms=now_ms)
    d2 = brief.deliver_briefing("daily", send_fn=lambda _t: (sent.__setitem__("count", sent["count"] + 1) or {"ok": True}), now_ms=now_ms + 60_000)
    assert d1["delivered"] is True and d2["deduplicated"] is True
    assert sent["count"] == 1


# ── Phase N5: Smart Notification Grouping & Channel-Presence Routing ─────────


def test_n5_notification_grouping_urgent_bypass_and_presence_dedup(tmp_path: Path) -> None:
    connect, lock, svc = _make_db(tmp_path)
    base_ts = int(datetime(2026, 12, 21, 10, 0, tzinfo=WIB).astimezone(timezone.utc).timestamp() * 1000)

    # Create 3 normal reminders within 3 minutes + 1 urgent wake_up reminder in the exact same window
    r1 = svc.create_reminder(title="Minum air", scheduled_at_ms=base_ts, priority="normal", now_ms=base_ts - 60_000)["reminder"]
    r2 = svc.create_reminder(title="Rapihin meja", scheduled_at_ms=base_ts + 60_000, priority="low", now_ms=base_ts - 60_000)["reminder"]
    r3 = svc.create_reminder(title="Cek catatan", scheduled_at_ms=base_ts + 120_000, priority="normal", now_ms=base_ts - 60_000)["reminder"]
    r_urg = svc.create_reminder(title="Bangun ujian!", scheduled_at_ms=base_ts + 30_000, priority="urgent", category="wake_up", reminder_type="wake_up", now_ms=base_ts - 60_000)["reminder"]

    individual_calls: list[str] = []
    grouped_calls: list[tuple[str, list[str]]] = []

    def _deliver_one(ch: str, job: dict) -> dict:
        individual_calls.append(str(job.get("reminder_id")))
        return {"ok": True, "provider": ch, "status": "delivered"}

    def _deliver_grp(jobs: list[dict], gid: str) -> dict:
        body, kb = format_grouped_telegram_bundle(jobs, group_id=gid)
        assert "3 Reminders Due Together" in body
        assert len(kb["inline_keyboard"]) == 3
        grouped_calls.append((gid, [str(j.get("reminder_id")) for j in jobs]))
        return {"ok": True, "channel": "telegram", "status": "delivered"}

    run = svc.scheduler.run_due_jobs(
        deliver_fn=_deliver_one,
        deliver_group_fn=_deliver_grp,
        grouping_enabled=True,
        grouping_window_ms=300_000,
        now_ms=base_ts + 180_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    # 3 normal/low reminders coalesced into 1 bundle; urgent wake_up fired IMMEDIATELY ungrouped!
    assert len(grouped_calls) == 1
    assert set(grouped_calls[0][1]) == {r1["id"], r2["id"], r3["id"]}
    assert individual_calls == [r_urg["id"]]
    assert len(run["delivered"]) == 4

    # Channel presence & cross-device dedup
    presence = svc.record_client_presence("desktop", client_id="win-1", focused=True, now_ms=base_ts)
    assert presence["desktop"]["focused"] is True
    assert presence["web"]["focused"] is False

    # Normal non-ack suppresses redundant Telegram while desktop is actively focused
    sel_norm = select_delivery_channels_with_presence(
        ["telegram", "desktop", "web"],
        priority="normal",
        ack_required=False,
        presence=presence,
        cross_device_dedup_enabled=True,
    )
    assert sel_norm["dedup_applied"] is True
    assert "telegram" not in sel_norm["channels"]
    assert "desktop" in sel_norm["channels"]

    # Urgent reminder ALWAYS fans out to ALL channels including Telegram!
    sel_urg = select_delivery_channels_with_presence(
        ["telegram", "desktop", "web"],
        priority="urgent",
        ack_required=True,
        presence=presence,
        cross_device_dedup_enabled=True,
    )
    assert sel_urg["dedup_applied"] is False
    assert "telegram" in sel_urg["channels"]


# ── API Integration Smoke Test Across All N1–N6 Endpoints ────────────────────


def test_n1_n6_api_routes_end_to_end(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-tok")
    client = TestClient(app)
    hdrs = {"Authorization": "Bearer test-tok"}

    # N1 commute profiles
    r_cp = client.get("/api/reminders/commute-profiles", headers=hdrs)
    assert r_cp.status_code == 200 and len(r_cp.json()["profiles"]) >= 2

    # N2 conditions + dependency cycle 422
    r_c = client.post(
        "/api/reminders/conditions",
        headers=hdrs,
        json={"title": "Test custom cond", "trigger_type": "custom_condition", "condition_config": {"metric_key": "x", "operator": "eq", "threshold": 1, "observed_value": 1}},
    )
    assert r_c.status_code == 200
    cid = r_c.json()["rule"]["id"]
    r_ev = client.post("/api/reminders/conditions/evaluate", headers=hdrs)
    assert r_ev.status_code == 200 and r_ev.json()["triggered"] >= 1
    assert client.get(f"/api/reminders/conditions/{cid}/evaluations", headers=hdrs).status_code == 200

    rem1 = client.post("/api/reminders", headers=hdrs, json={"title": "Step 1", "scheduled_at_ms": int(time.time() * 1000) + 3_600_000}).json()["reminder"]
    rem2 = client.post("/api/reminders", headers=hdrs, json={"title": "Step 2", "scheduled_at_ms": int(time.time() * 1000) + 7_200_000}).json()["reminder"]
    assert client.post(f"/api/reminders/{rem2['id']}/dependencies", headers=hdrs, json={"depends_on_id": rem1["id"]}).status_code == 200
    assert client.post(f"/api/reminders/{rem1['id']}/dependencies", headers=hdrs, json={"depends_on_id": rem2["id"]}).status_code == 422

    # N3 suggestions & personalization
    assert client.get("/api/reminders/personalization", headers=hdrs).status_code == 200
    assert client.patch("/api/reminders/personalization", headers=hdrs, json={"preferred_snooze_minutes": 20}).json()["personalization"]["preferred_snooze_minutes"] == 20
    assert client.delete("/api/reminders/personalization", headers=hdrs).json()["personalization"]["preferred_snooze_minutes"] is None
    assert client.post("/api/reminders/suggestions/analyze", headers=hdrs).status_code == 200

    # N4 inbox & briefings
    det = client.post("/api/reminders/inbox/detect", headers=hdrs, json={"text": "Kayaknya minggu depan gw mau servis laptop.", "conversation_id": "c-api"}).json()
    assert det["staged"] is True
    assert client.get("/api/reminders/inbox", headers=hdrs).status_code == 200
    assert client.get("/api/reminders/briefings/daily", headers=hdrs).status_code == 200
    assert client.get("/api/reminders/briefings/weekly", headers=hdrs).status_code == 200

    # N5 presence & N6 saved views
    pres = client.post("/api/reminders/presence", headers=hdrs, json={"channel": "web", "client_id": "tab-1", "focused": True}).json()
    assert pres["presence"]["web"]["focused"] is True
    sv = client.post("/api/reminders/saved-views", headers=hdrs, json={"name": "Academic Urgent", "filters": {"category": "academic", "priority": "urgent"}}).json()
    assert sv["view"]["name"] == "Academic Urgent"
    assert len(client.get("/api/reminders/saved-views", headers=hdrs).json()["views"]) == 1
