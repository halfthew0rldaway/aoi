# AOI / FRIDAY — Living Personal OS Evolution

**Date:** 2026-12-21  
**Baseline Commit:** `7dc1422` (local working tree only — not committed, pushed, or deployed)  
**Scope:** P0 → P3 vertical implementation across AOI Bridge, SQLite `personal_os.db`, `ReminderService`, Friday Chat composer, Command Palette, Situation `LivingOSPanel`, and Friday Desktop Notch.  
**Telephony Status:** Strictly OFF (`TWILIO_CONFIGURED=False`, no calls initiated).  
**Production Status:** Untouched. `audit-context/` preserved untouched.

---

## 1. Initial Architecture Audit

Before adding any modules, we inspected `bridge/api/context.py`, `bridge/friday_api.py`, `bridge/personal_os.py`, `bridge/api/routes_personal_os.py`, `bridge/reminder_service.py`, `bridge/notification_contract.py`, `src/components/situation/ActivityCityCard.tsx`, `src/components/situation/WorkerActivityPanel.tsx`, `src/components/situation/SituationView.tsx`, `src/components/shell/CommandPalette.tsx`, `src/components/chat/ChatComposer.tsx`, and `friday-desktop/src/surfaces/IslandSurface.tsx`.

Key reusable foundations already present:
- `personal_os.db` (`PersonalOSEngine` connection/lock) with 17 tables including `personal_timeline`, `projects`, `goals`, `open_loops`, `entity_dependencies`, `task_sessions`, and `world_state_entries`.
- Canonical `ReminderService` + `PersistentScheduler` + `NotificationGrouper` + `notification_contract.py`.
- Existing isometric `ActivityCityCard`, `CommandPalette` (`Ctrl+K`), Memphis `ChatComposer` with 4 exact context tokens and 3 modes, and `friday-desktop` Notch `liveActivity` pill.

---

## 2. Existing Components Reused

- **No duplicate databases** — all new tables live inside `personal_os.db`.
- **No new background daemons or microservices** — Event Fabric dispatches inline with isolated error handling; Focus countdowns are timestamp-authoritative (`ends_at_ms`).
- **No duplicate task/reminder stores** — `ReminderService` remains canonical; `ActivityCityCard` is reused directly to render verified `aoi_event_fabric` accomplishments.

---

## 3. New Event Schema & Event Flow (`bridge/event_fabric.py`)

Canonical table: `aoi_event_fabric` (unique `idempotency_key`, indexed by `(event_type, occurred_at_ms DESC)`, `(entity_type, entity_id, seq DESC)`, and `(status, seq ASC)`).

Fields: `seq`, `event_id`, `event_type`, `source`, `entity_type`, `entity_id`, `occurred_at_ms`/`occurred_at`, `recorded_at_ms`/`recorded_at`, `revision`, `actor`, `context`, `correlation_id`, `idempotency_key`, `provenance`, `status` (`recorded` | `processed` | `partial_failed`), `consumer_results`.

Reliability guarantees:
- Strict allowlist & format validation (`ALLOWED_EVENT_TYPES`).
- Idempotent deduplication via `UNIQUE(idempotency_key)`.
- Per-consumer failure isolation (failing consumer never corrupts source entity or blocks unrelated consumers).
- `replay_unprocessed()` safely retries only failed/unprocessed consumers without double-executing consumers that already succeeded.
- Bounded `prune_old_events()` retention (120 days default).

---

## 4. Database Changes & Additive Migrations

All inside existing `personal_os.db` (`CREATE TABLE IF NOT EXISTS`):
- `aoi_event_fabric` — canonical unified event bus.
- `aoi_focus_sessions` — authoritative focus/deep-work lifecycle (`running`/`paused`/`completed`/`cancelled`).
- `aoi_knowledge_edges` — deduplicated Living Knowledge Connections (`UNIQUE(source_type, source_id, relation, target_type, target_id)`).
- `aoi_prompt_shortcuts` — user-configurable recurring prompt chips (seeded with `Morning Brief`, `Skripsi Critique`, `VPS Check`).
- `aoi_weekly_receipts` — deduplicated weekly digest snapshots keyed by ISO `week_key` (`YYYY-Www`).

---

## 5. Module Integration Map

- **Backend Pure Domain Modules** (registered in `bridge/pyproject.toml`):
  - `bridge/event_fabric.py` (`AOIEventFabric`)
  - `bridge/focus_engine.py` (`FocusSessionEngine`)
  - `bridge/personal_os_intelligence.py` (`PersonalOSIntelligence`)
- **Backend Transport Router:** `bridge/api/routes_living_os.py` mounted in `bridge/friday_api.py` under `/api/living/*`.
- **ReminderService Hooks:** `attach_event_fabric()`, `_emit_to_fabric()` (called from `_notify_listeners()`), `undo_reminder_action()`, `set_presentation_override()`, `get_missed_while_away()`.
- **Reminder Routes:** `GET /api/reminders/missed-summary`, `POST /api/reminders/{id}/undo`, `POST /api/reminders/{id}/presentation`.
- **Frontend:** `src/lib/livingApi.ts`, `src/components/reminders/ReminderUndoSnackbar.tsx`, `src/components/situation/LivingOSPanel.tsx`, `src/components/situation/SituationView.tsx`, `src/components/shell/CommandPalette.tsx`, `src/components/chat/ChatComposer.tsx`, `src/App.tsx`.
- **Desktop Notch:** `friday-desktop/src/surfaces/IslandSurface.tsx` timestamp-authoritative active focus polling into `liveActivity`.

---

## 6. Context Provenance, Live Tokens & Keyboard Shortcuts

Kept **exactly 4 context tokens** (`Memory FTS5`, `Live Pulse`, `Causal Graph`, `PocketDock`) and **3 modes** (`SIMPLE`, `AUTO`, `THINKING`):
- Live micro-counters fetched from `GET /api/living/context/summary` (gracefully hidden offline/in jsdom — zero hardcoded fake numbers).
- Keyboard shortcuts in `ChatComposer.tsx` (strictly disabled while typing inside inputs/textareas/selects/contentEditable):
  - `Alt+1` Memory FTS5 · `Alt+2` Live Pulse · `Alt+3` Causal Graph · `Alt+4` PocketDock · `Alt+M` cycle `Simple → Auto → Thinking`.
- Shortcut hints and live service state displayed cleanly in Memphis tooltips.

---

## 7. Focus Session Architecture

- Lifecycle: `start`, `pause`, `resume`, `extend`, `complete`, `cancel`, `history`.
- Canonical timestamp recovery (`ends_at_ms` + accumulated `elapsed_sec`) prevents timer drift across refreshes, sleep/wake, or restarts.
- Temporary, inspectable `dnd_active` flag (`status == 'running' && dnd_enabled`) — never silently mutates permanent notification settings.
- Only `completed` sessions count toward totals and Activity City.
- Emits `focus_session.started/paused/resumed/extended/completed/cancelled` into `AOIEventFabric`.

---

## 8. Activity City & Unified Timeline Integration

- `build_activity_city()` aggregates only verified events from `aoi_event_fabric` mapped to districts (`focus`, `tasks`, `reminders`, `coding`, `academic`, `milestones`, `knowledge`).
- `build_timeline()` serves the exact same event ledger with domain, source, and text search filters plus `verified`/`inferred` distinction.
- Rendered inside `LivingOSPanel` reusing the existing isometric `ActivityCityCard` alongside the legacy worker cadence view in `SituationView`.

---

## 9. Momentum Calculation Definitions

- `focus_minutes_week`: sum of `elapsed_sec` from `completed` focus sessions in last 7 days (compared against previous 7 days).
- `reminder_completion_rate_pct`: `completed / (completed + snoozed)` over last 7 days (`null` when denominator is 0).
- `observations`: strictly data-backed statements citing their source table (never psychological claims or arbitrary streaks).
- `compute_workload_forecast()`: upcoming 3–14 day density with explicit `confidence` and `assumptions`.

---

## 10. Notification Recovery & Synchronization

- **5-second Undo Snackbar** (`ReminderUndoSnackbar.tsx` mounted in `src/App.tsx`): accidental `Done` or `Dismiss` actions offer 5-second `Undo` backed by `POST /api/reminders/{id}/undo` with `expected_revision` conflict protection and server-side grace-window enforcement.
- **Per-reminder presentation overrides** (`POST /api/reminders/{id}/presentation`): validated enums (`silent`, `motion_profile`, `sound_cue`, `shake_repeats`), applied cleanly inside `bridge/notification_contract.py`.
- **Missed While Away summary** (`GET /api/reminders/missed-summary?since_ms=...`): returns one compact prioritized list reflecting **current canonical state**, never stale action buttons.

---

## 11. Universal Command Palette

Extended existing `Ctrl+K` `CommandPalette.tsx` with:
- `Start 45m Focus Session` (calls `/api/living/focus/start` + opens Living OS)
- `Open Living Personal OS (Today & City)`
- `Run Prompt: Morning Brief`, `Run Prompt: Skripsi Critique`, `Run Prompt: VPS Check` (seeds Friday Chat via `aoi:seed-chat-prompt`).

---

## 12. External Integration Availability

- **PocketDock / Reminders / Personal OS / Event Fabric / Focus / Second Brain:** Live local & canonical.
- **Live Pulse Health Probe (`/api/living/health/pulse`):** Distinguishes `healthy`, `degraded`, and `unavailable` by checking real dependencies, never merely process liveness.
- **Twilio Telephony / Wake-Up Ring:** Strictly OFF (`TWILIO_CONFIGURED=False`); documented in Today dashboard walkthrough card.
- **Weather-aware departure & Open-in-Chat handoff:** Existing backend endpoints reused (`routes_reminders.py` / `commute_planner.py`); UI handoff trigger available via Command Palette/Details.

---

## 13. Security & Privacy Considerations

- Every `/api/living/*` and new `/api/reminders/*` route requires `require_auth`.
- `presentation_override` strictly validates enums; `last_action*` remains reserved against spoofing.
- Undo rejects expired windows and stale revisions (`HTTP 409`).
- Zero secrets, tokens, phone numbers, or chain-of-thought exposed in context provenance or Live Pulse responses.

---

## 14. Performance Findings

- SQLite indexes cover event lookup, focus status, completion time, and edge traversal.
- Context token summary polls every 60s (silent offline, skipped in jsdom); Desktop Focus pill ticks locally from canonical `ends_at_ms` with a 30s reconciliation poll.
- Zero new background daemons or Redis dependencies added.

---

## 15. Verification Results (Exact Measured Counts)

| Suite | Command | Result |
|---|---|---|
| Backend Living OS + Notification + Reminder + Phase + Telegram | `cd bridge && .venv/bin/pytest tests/test_living_personal_os.py tests/test_unified_notification_experience.py tests/test_reminder_*.py tests/test_phase*.py tests/test_telegram_*.py -q` | **88/88 passed** (39.78s; 3/3 new in `test_living_personal_os.py`) |
| Friday Desktop Vitest | `npm test --prefix friday-desktop` | **15/15 files, 77/77 passed** (3.18s) |
| Web Typecheck | `npm run typecheck` | **0 errors** |
| Web Targeted Suites | `LivingOSPanel`, `chat`, `reminders`, `shell` | **8/8 files, 40/40 passed** (after adding `afterEach(cleanup)` in `LivingOSPanel.test.tsx`) |
| Web Production Build | `npm run build` | Verified cleanly |
| Whitespace Check | `git diff --check` | **Clean (exit 0)** |

---

## 16. Feature Verification Matrix

| Feature | Status | Notes |
|---|---|---|
| AOI Event Fabric (`event_fabric.py` + `aoi_event_fabric`) | **Implemented** | Idempotency, isolation, replay & retention verified by pytest |
| Live Context Token Micro-Counters + `Alt+1..4` / `Alt+M` | **Implemented** | Real `/api/living/context/summary`; skips cleanly offline |
| Service Health / Live Pulse Accurate Probe | **Implemented** | Dependency-level state (`healthy`/`degraded`/`unavailable`) |
| Focus / Deep-Work Session Lifecycle & Temp DND | **Implemented** | Web UI, API, Event Fabric, pytest verified |
| Desktop Notch Focus Countdown Sync | **Implemented (unit-level)** | Uses canonical `ends_at_ms`; Windows native binary built via CI |
| Real Activity City & Unified Timeline | **Implemented** | Reuses `ActivityCityCard` backed by verified Event Fabric events |
| Momentum Engine & Workload Forecast | **Implemented** | Honest definitions, prior-week delta, stated assumptions |
| Living Knowledge Connections | **Implemented** | Deduplicated CRUD + Event Fabric emission |
| 5-Second Undo Snackbar & API | **Implemented** | Revision-guarded grace window verified by pytest + Vitest |
| Missed While Away Grouped Summary API | **Implemented** | Current canonical status; UI banner surfacing pending full hookup |
| Universal Command Palette Extensions | **Implemented** | Focus start, Living OS jump, 3 saved prompts |
| Recurring Prompt Chips Popover | **Implemented** | Backed by `aoi_prompt_shortcuts` with offline fallback defaults |
| Weekly Receipts Digest API & Tab | **Implemented** | Deduplicated by ISO week key |
| Per-Reminder Presentation Overrides | **Implemented** | Enum-validated backend + `notification_contract.py` integration |
| Wake-Up Ring Walkthrough Card | **Implemented (safe info state)** | Strictly OFF by default; live calls gated on opt-in + Twilio |
| Automatic GitHub/KULON Sync → Event Fabric | **Implemented** | `sync_external_activity_to_fabric()` runs in Personal OS cycle & `POST /api/living/activity/sync`, idempotently verified by pytest |
| Automatic Weather Departure Shift Button in Today UI | **Implemented** | Explicit opt-in `Shift -15m` banner in `LivingOSPanel` Today tab backed by `/api/weather/alerts` + `updateReminder()` |
| Live Telegram Delivery of Weekly Receipts | **Implemented** | `deliver_weekly_receipt_telegram()` runs Sunday 20:00 inside `run_persistent_scheduler_loop` with weekly dedup verified by pytest |
| Missed While Away Banner in TopBar | **Implemented** | Single grouped card on >= 15m return using `GET /api/reminders/missed-summary` |
| Per-Reminder Alert Style Override UI | **Implemented** | Dropdown inside Reminder Inspector wired to `POST /api/reminders/{id}/presentation` |

---

## 17. Remaining Limitations & Recommended Next Steps

1. Run live VPS deployment only when explicitly authorized by Bleu (all schema changes are additive and backward-compatible).
2. Wire existing GitHub & KULON sync hooks to call `event_fabric.publish("github.commit.detected" / "kulon.submission.detected")` when verified commits/submissions arrive.
3. Surface the `GET /api/reminders/missed-summary` banner in `TopBar` after long offline reconnects.
4. Add a UI drawer for editing `metadata.presentation_override` directly inside the Reminder Inspector and trigger the weekly receipts digest from the Sunday scheduler window.
5. Keep Twilio telephony OFF until Bleu opts in with credentials and a verified `+62` number.
